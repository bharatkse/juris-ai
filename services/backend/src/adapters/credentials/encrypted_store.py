"""
EncryptedCredentialStore: the CredentialStore (core/credentials.py) the
LLM clients read their API key through, once per call.

- Precedence: a key stored from the admin UI (llm_provider_credentials,
  AES-256-GCM sealed), then the provider's env var, then none
  (LLMCredentialMissingError).
- Caches the sealed rows only, never a decrypted key: every
  ``get_api_key()`` decrypts again. The cache is dropped when a write is
  notified (Postgres channel llm_credentials_changed, listened to by
  RuntimeSettingsService) and after ``ttl_seconds`` as a safety net.
- A row that can't be decrypted raises CredentialDecryptError (same
  client-facing path as a missing key), logged at error level with the
  provider and key version only, and counted.
- If the table can't be read, the last rows read stay in use (none yet:
  env), with a warning: a credential read never fails a request on its own.
- ``verify_startup()`` refuses to start with rows the configured master
  keys can't open, rather than silently falling back to env.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import SecretStr

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.repositories.llm_credential import LLMCredentialRepository
from adapters.security.credential_crypto import (
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
)
from core.credentials import CredentialSourceEnum, CredentialStatus
from core.enums import LLMProviderEnum
from core.exceptions.credentials import (
    CredentialDecryptError,
    CredentialStorageConfigError,
    LLMCredentialMissingError,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.persistence.sqlalchemy.models.llm_credential import LLMProviderCredential

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _SealedRow:
    sealed: SealedCredential
    fingerprint: str
    updated_at: datetime
    version: int


class EncryptedCredentialStore:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        cipher: StorageCipher | None,
        env_keys: Mapping[LLMProviderEnum, SecretStr | None],
        ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._env_keys = {
            provider: key
            for provider, key in env_keys.items()
            if key is not None and key.get_secret_value()
        }
        self._ttl = ttl_seconds
        self._clock = clock
        self._rows: dict[str, _SealedRow] = {}
        self._loaded_at: float | None = None
        self._stale = True
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return (
            f"EncryptedCredentialStore(storage={'on' if self._cipher is not None else 'off'}, "
            f"env_providers={sorted(p.value for p in self._env_keys)})"
        )

    # -- CredentialStore -----------------------------------------------------

    async def get_api_key(self, provider: LLMProviderEnum) -> SecretStr:
        row = (await self._load()).get(provider.value)
        if row is not None:
            return SecretStr(self._open(provider, row))
        env_key = self._env_keys.get(provider)
        if env_key is not None:
            return env_key
        raise LLMCredentialMissingError(provider=provider.value)

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus:
        row = (await self._load()).get(provider.value)
        if row is not None:
            return CredentialStatus(
                provider=provider,
                source=CredentialSourceEnum.DB,
                fingerprint=row.fingerprint,
                updated_at=row.updated_at,
                version=row.version,
            )
        source = (
            CredentialSourceEnum.ENV if provider in self._env_keys else CredentialSourceEnum.NONE
        )
        return CredentialStatus(provider=provider, source=source)

    def invalidate(self, provider: str | None = None) -> None:
        # The table is a handful of rows: one provider's change reloads all.
        log.info("Provider credentials cache dropped.", extra={"provider": provider or "*"})
        self._stale = True

    # -- startup -------------------------------------------------------------

    async def verify_startup(self, *, expected_providers: Iterable[LLMProviderEnum]) -> None:
        """
        Fail (CredentialStorageConfigError) when stored rows exist but no
        master key is configured, or a row was sealed under a key version
        that isn't configured. Warn for each expected provider with no
        key anywhere. Database errors propagate: startup needs the DB.
        """

        async with self._session_factory() as session:
            rows = await LLMCredentialRepository(session=session).list_all()

        if rows and self._cipher is None:
            raise CredentialStorageConfigError(
                f"llm_provider_credentials holds {len(rows)} stored key(s) but "
                "LLM_CREDENTIALS_MASTER_KEY is not set; refusing to fall back to env keys."
            )
        if self._cipher is not None:
            unreadable = sorted(
                f"{row.provider} (key version {row.key_version})"
                for row in rows
                if row.key_version not in self._cipher.versions
            )
            if unreadable:
                raise CredentialStorageConfigError(
                    "No master key is configured for the key version of: "
                    + ", ".join(unreadable)
                    + ". Set LLM_CREDENTIALS_PREVIOUS_MASTER_KEY/_KEY_VERSION, "
                    "or run the rotation with the old key still configured."
                )

        self._replace_rows(rows)

        for provider in expected_providers:
            if provider.value not in self._rows and provider not in self._env_keys:
                log.warning(
                    "An LLM provider in use has no API key; its calls will fail until one is set.",
                    extra={"operation": "llm_credentials_startup", "provider": provider.value},
                )

    # -- internals -----------------------------------------------------------

    def _open(self, provider: LLMProviderEnum, row: _SealedRow) -> str:
        """Decrypt a row for one call. The plaintext is returned, never kept."""

        try:
            if self._cipher is None:
                raise CredentialCipherError()
            return self._cipher.decrypt(provider.value, row.sealed).decode("utf-8")
        except (CredentialCipherError, UnicodeDecodeError):
            log.error(
                "A stored provider API key could not be decrypted.",
                extra={
                    "operation": "llm_credential_decrypt",
                    "provider": provider.value,
                    "key_version": row.sealed.key_version,
                },
            )
            metrics.record_llm_credential_decrypt_failure(provider=provider.value)
            raise CredentialDecryptError(
                provider=provider.value, key_version=row.sealed.key_version
            ) from None

    def _is_stale(self) -> bool:
        return (
            self._stale or self._loaded_at is None or self._clock() - self._loaded_at >= self._ttl
        )

    async def _load(self) -> dict[str, _SealedRow]:
        if not self._is_stale():
            return self._rows
        async with self._lock:
            if not self._is_stale():
                return self._rows
            try:
                async with self._session_factory() as session:
                    rows = await LLMCredentialRepository(session=session).list_all()
            except Exception as exc:
                log.warning(
                    "Provider credentials could not be read; using the last rows read.",
                    extra={
                        "operation": "llm_credentials_refresh",
                        "error_type": type(exc).__name__,
                    },
                )
                # Try again after the TTL, not on every call before then.
                self._loaded_at = self._clock()
                self._stale = False
                return self._rows
            self._replace_rows(rows)
        return self._rows

    def _replace_rows(self, rows: Iterable[LLMProviderCredential]) -> None:
        self._rows = {
            row.provider: _SealedRow(
                sealed=SealedCredential(
                    ciphertext=row.ciphertext, nonce=row.nonce, key_version=row.key_version
                ),
                fingerprint=row.fingerprint,
                updated_at=row.updated_at,
                version=row.version,
            )
            for row in rows
        }
        self._loaded_at = self._clock()
        self._stale = False
