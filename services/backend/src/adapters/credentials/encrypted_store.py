"""
EncryptedCredentialStore: the CredentialStore (core/credentials.py) the
LLM clients read their API key through, once per call.

- One shared key per provider: the stored one (llm_provider_settings), then
  the provider's env var, then none (LLMCredentialMissingError). The result
  says which (ResolvedApiKey.source), for usage recording.
- Caches sealed rows only, never a decrypted key: every ``get_api_key()``
  decrypts again. Whether a row opens is remembered per row version (a
  boolean, not the key), so ``key_status()`` needs no decrypt per read. A
  write's notification (channel llm_credentials_changed, payload the
  provider, listened to by RuntimeSettingsService) drops the rows;
  ``ttl_seconds`` is the safety net.
- A stored row that can't be opened (the app secret changed since it was
  stored) is key_invalid: never a startup failure. One warning per
  provider and row version; a call raises CredentialDecryptError (same
  client-facing path as a missing key), and a role on that provider falls
  back down its chain (core.llm_roles.resolve_role: key_invalid).
- If the table can't be read, the last rows read stay in use (none yet:
  env), with a warning: a credential read never fails a request on its own.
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
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import (
    LLMProviderSettingRepository,
)
from adapters.security.credential_crypto import (
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
)
from core.credentials import KeySourceEnum, ProviderKeyStatus, ResolvedApiKey
from core.enums import LLMProviderEnum
from core.exceptions.credentials import CredentialDecryptError, LLMCredentialMissingError
from core.llm_models import KeyStatusEnum

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.persistence.sqlalchemy.models.llm_provider_setting import LLMProviderSetting

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _SealedRow:
    sealed: SealedCredential
    fingerprint: str
    updated_at: datetime
    version: int


def _sealed_row(row: LLMProviderSetting) -> _SealedRow:
    return _SealedRow(
        sealed=SealedCredential(ciphertext=row.encrypted_api_key, nonce=row.api_key_nonce),
        fingerprint=row.api_key_fingerprint,
        updated_at=row.updated_at,
        version=row.version,
    )


class EncryptedCredentialStore:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        cipher: StorageCipher,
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
        # (provider, row version) -> whether it opens. Never the key.
        self._opens: dict[tuple[str, int], bool] = {}
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return f"EncryptedCredentialStore(env_providers={sorted(p.value for p in self._env_keys)})"

    # -- CredentialStore -----------------------------------------------------

    async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
        row = (await self._load()).get(provider.value)
        if row is not None:
            return ResolvedApiKey(
                key=SecretStr(self._open(provider, row)), source=KeySourceEnum.GLOBAL
            )
        env_key = self._env_keys.get(provider)
        if env_key is not None:
            return ResolvedApiKey(key=env_key, source=KeySourceEnum.ENV)
        raise LLMCredentialMissingError(provider=provider.value)

    async def key_status(self, provider: LLMProviderEnum) -> ProviderKeyStatus:
        row = (await self._load()).get(provider.value)
        if row is not None:
            return ProviderKeyStatus(
                provider=provider,
                key_status=KeyStatusEnum.READY
                if self._opens_row(provider, row)
                else KeyStatusEnum.INVALID,
                fingerprint=row.fingerprint,
                updated_at=row.updated_at,
            )
        if provider in self._env_keys:
            return ProviderKeyStatus(
                provider=provider, key_status=KeyStatusEnum.READY, from_env=True
            )
        return ProviderKeyStatus(provider=provider, key_status=KeyStatusEnum.NONE)

    def invalidate(self, payload: str | None = None) -> None:
        """Drop the cached rows (a write's notification names one provider; all go)."""

        log.info("Provider credentials cache dropped.", extra={"scope": payload or "*"})
        self._stale = True

    # -- writes (LLMCredentialService) ----------------------------------------

    def has_env_key(self, provider: LLMProviderEnum) -> bool:
        return provider in self._env_keys

    def seal(self, provider: LLMProviderEnum, api_key: SecretStr) -> SealedCredential:
        return self._cipher.encrypt(provider.value, api_key.get_secret_value().encode("utf-8"))

    # -- startup -------------------------------------------------------------

    async def check_startup(self, *, expected_providers: Iterable[LLMProviderEnum]) -> None:
        """
        Never fails startup on a key. Warns once per stored key that can't
        be opened (re-enter it), and per expected provider with no key at
        all. Database errors propagate: startup needs the DB.
        """

        async with self._session_factory() as session:
            rows = await LLMProviderSettingRepository(session=session).list_all()
        self._replace(rows)
        for name, row in self._rows.items():
            self._opens_row(LLMProviderEnum(name), row)
        for provider in expected_providers:
            if provider.value not in self._rows and provider not in self._env_keys:
                log.warning(
                    "An LLM provider in use has no API key; its calls will fail until one is set.",
                    extra={"operation": "llm_credentials_startup", "provider": provider.value},
                )

    # -- internals -----------------------------------------------------------

    def _opens_row(self, provider: LLMProviderEnum, row: _SealedRow) -> bool:
        """Whether the row opens, remembered per version; the plaintext is dropped at once."""

        cache_key = (provider.value, row.version)
        known = self._opens.get(cache_key)
        if known is not None:
            return known
        try:
            self._cipher.decrypt(provider.value, row.sealed)
            opens = True
        except CredentialCipherError:
            opens = False
            self._warn_unreadable(provider)
        self._opens[cache_key] = opens
        return opens

    def _open(self, provider: LLMProviderEnum, row: _SealedRow) -> str:
        """Decrypt a row for one call. The plaintext is returned, never kept."""

        try:
            plaintext = self._cipher.decrypt(provider.value, row.sealed).decode("utf-8")
        except (CredentialCipherError, UnicodeDecodeError):
            if self._opens.get((provider.value, row.version)) is not False:
                self._opens[(provider.value, row.version)] = False
                self._warn_unreadable(provider)
            metrics.record_llm_credential_decrypt_failure(provider=provider.value)
            raise CredentialDecryptError(provider=provider.value) from None
        self._opens[(provider.value, row.version)] = True
        return plaintext

    def _warn_unreadable(self, provider: LLMProviderEnum) -> None:
        log.warning(
            "A stored provider API key can't be opened (the app secret changed?); "
            "it needs to be entered again. Calls to this provider fall back.",
            extra={"operation": "llm_credential_unreadable", "provider": provider.value},
        )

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
                    rows = await LLMProviderSettingRepository(session=session).list_all()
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
            self._replace(rows)
        return self._rows

    def _replace(self, rows: Iterable[LLMProviderSetting]) -> None:
        self._rows = {row.provider: _sealed_row(row) for row in rows}
        self._loaded_at = self._clock()
        self._stale = False
