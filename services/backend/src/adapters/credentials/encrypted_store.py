"""
EncryptedCredentialStore: the CredentialStore (core/credentials.py) the
LLM clients read their API key through, once per call.

- Precedence for a call: the request user's own key (llm_provider_settings
  row owned by them; only while llm.user_api_keys_enabled, and not inside
  core.credentials.without_user_keys()), then the global stored key, then
  the provider's env var, then none (LLMCredentialMissingError). The user
  comes from the request context: a background task started from a turn
  inherits it; one with no user gets global, then env. The result says
  which (ResolvedApiKey.source), for usage recording.
- Caches sealed rows only, never a decrypted key: every ``get_api_key()``
  decrypts again. Rows are cached per (owner, provider): the global rows
  together, a user's row (or its absence) on first use. A write's
  notification (channel llm_credentials_changed, payload
  "<owner or global>:<provider>", listened to by RuntimeSettingsService)
  drops that entry; ``ttl_seconds`` is the safety net.
- A row that can't be decrypted raises CredentialDecryptError (same
  client-facing path as a missing key), logged at error level with the
  provider and key version only, and counted.
- If the table can't be read, the last rows read stay in use (none yet:
  env), with a warning: a credential read never fails a request on its own.
- ``verify_startup()`` refuses to start with any row, global or a user's,
  that the configured master keys can't open.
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
    GLOBAL_OWNER,
    LLMProviderSettingRepository,
    credential_scope,
)
from adapters.security.credential_crypto import (
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
)
from core.credentials import (
    CredentialSourceEnum,
    CredentialStatus,
    KeySourceEnum,
    ResolvedApiKey,
    UserKeyStatus,
    user_keys_suppressed,
)
from core.enums import LLMProviderEnum
from core.exceptions.credentials import (
    CredentialDecryptError,
    CredentialStorageConfigError,
    LLMCredentialMissingError,
    LLMCredentialStorageUnconfiguredError,
)
from core.request_context import current_request_context
from core.runtime_config import RuntimeConfig, current_runtime_config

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


@dataclass(frozen=True, slots=True)
class _UserEntry:
    """A user's row for one provider, or None: they have no key for it."""

    row: _SealedRow | None
    loaded_at: float


def _sealed_row(row: LLMProviderSetting) -> _SealedRow:
    return _SealedRow(
        sealed=SealedCredential(
            ciphertext=row.encrypted_api_key,
            nonce=row.api_key_nonce,
            key_version=row.api_key_version,
        ),
        fingerprint=row.api_key_fingerprint,
        updated_at=row.updated_at,
        version=row.version,
    )


class EncryptedCredentialStore:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        cipher: StorageCipher | None,
        env_keys: Mapping[LLMProviderEnum, SecretStr | None],
        ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        config: Callable[[], RuntimeConfig] = current_runtime_config,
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
        # The turn's pinned runtime config: llm.user_api_keys_enabled.
        self._config = config
        self._global: dict[str, _SealedRow] = {}
        self._global_loaded_at: float | None = None
        self._global_stale = True
        self._users: dict[tuple[str, str], _UserEntry] = {}
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return (
            f"EncryptedCredentialStore(storage={'on' if self._cipher is not None else 'off'}, "
            f"env_providers={sorted(p.value for p in self._env_keys)})"
        )

    # -- CredentialStore -----------------------------------------------------

    async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
        context = current_request_context()
        user_id = context.user_id if context is not None else None
        if user_id is not None and self.user_keys_enabled() and not user_keys_suppressed():
            row = await self._user_row(user_id, provider)
            if row is not None:
                return ResolvedApiKey(
                    key=SecretStr(self._open(user_id, provider, row)), source=KeySourceEnum.USER
                )
        row = (await self._load_global()).get(provider.value)
        if row is not None:
            return ResolvedApiKey(
                key=SecretStr(self._open(None, provider, row)), source=KeySourceEnum.GLOBAL
            )
        env_key = self._env_keys.get(provider)
        if env_key is not None:
            return ResolvedApiKey(key=env_key, source=KeySourceEnum.ENV)
        raise LLMCredentialMissingError(provider=provider.value)

    def invalidate(self, payload: str | None = None) -> None:
        """
        Drop a cached row: ``payload`` is a write's notification,
        "<owner or global>:<provider>"; None drops everything (TTL refresh,
        a reconnected listener that may have missed notifications).
        """

        log.info("Provider credentials cache dropped.", extra={"scope": payload or "*"})
        if payload is None:
            self._global_stale = True
            self._users.clear()
            return
        owner, _, provider = payload.partition(":")
        if owner == GLOBAL_OWNER or not provider:
            self._global_stale = True
        else:
            self._users.pop((owner, provider), None)

    # -- views, without decrypting ------------------------------------------------

    def user_keys_enabled(self) -> bool:
        return self._config().llm_user_api_keys_enabled

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus:
        """The global key's state (admin view): stored, env or none."""

        row = (await self._load_global()).get(provider.value)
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

    async def user_status(self, user_id: str, provider: LLMProviderEnum) -> UserKeyStatus:
        """A user's own key for the provider, and whether a global/env key backs it."""

        row = await self._user_row(user_id, provider)
        return UserKeyStatus(
            provider=provider,
            has_own_key=row is not None,
            global_available=await self.global_available(provider),
            fingerprint=row.fingerprint if row is not None else None,
            updated_at=row.updated_at if row is not None else None,
            version=row.version if row is not None else 0,
        )

    async def global_available(self, provider: LLMProviderEnum) -> bool:
        return provider.value in await self._load_global() or provider in self._env_keys

    # -- writes (LLMCredentialService) ----------------------------------------

    @property
    def can_store(self) -> bool:
        """Whether a master key is configured, so keys can be stored."""

        return self._cipher is not None

    def has_env_key(self, provider: LLMProviderEnum) -> bool:
        """Whether the provider's env var holds a key (the last fallback)."""

        return provider in self._env_keys

    def seal(
        self, owner_user_id: str | None, provider: LLMProviderEnum, api_key: SecretStr
    ) -> SealedCredential:
        """Encrypt a key for its row under the current master key version."""

        if self._cipher is None:
            raise LLMCredentialStorageUnconfiguredError()
        return self._cipher.encrypt(
            credential_scope(owner_user_id, provider.value),
            api_key.get_secret_value().encode("utf-8"),
        )

    # -- startup -------------------------------------------------------------

    async def verify_startup(self, *, expected_providers: Iterable[LLMProviderEnum]) -> None:
        """
        Fail (CredentialStorageConfigError) when stored rows, global or a
        user's, exist but no master key is configured, or a row was sealed
        under a key version that isn't configured. Warn for each expected
        provider with no global key anywhere. Database errors propagate:
        startup needs the DB.
        """

        async with self._session_factory() as session:
            rows = await LLMProviderSettingRepository(session=session).list_all()

        if rows and self._cipher is None:
            raise CredentialStorageConfigError(
                f"llm_provider_settings holds {len(rows)} stored key(s) but "
                "LLM_CREDENTIALS_MASTER_KEY is not set; refusing to fall back to env keys."
            )
        if self._cipher is not None:
            versions = self._cipher.versions
            unreadable = sorted(
                {
                    f"{'user keys' if row.owner_user_id else 'global'} {row.provider} "
                    f"(key version {row.api_key_version})"
                    for row in rows
                    if row.api_key_version not in versions
                }
            )
            if unreadable:
                raise CredentialStorageConfigError(
                    "No master key is configured for the key version of: "
                    + ", ".join(unreadable)
                    + ". Set LLM_CREDENTIALS_PREVIOUS_MASTER_KEY/_KEY_VERSION, "
                    "or run the rotation with the old key still configured."
                )

        self._replace_global(row for row in rows if row.owner_user_id is None)

        for provider in expected_providers:
            if provider.value not in self._global and provider not in self._env_keys:
                log.warning(
                    "An LLM provider in use has no API key; its calls will fail until one is set.",
                    extra={"operation": "llm_credentials_startup", "provider": provider.value},
                )

    # -- internals -----------------------------------------------------------

    def _open(self, owner_user_id: str | None, provider: LLMProviderEnum, row: _SealedRow) -> str:
        """Decrypt a row for one call. The plaintext is returned, never kept."""

        try:
            if self._cipher is None:
                raise CredentialCipherError()
            return self._cipher.decrypt(
                credential_scope(owner_user_id, provider.value), row.sealed
            ).decode("utf-8")
        except (CredentialCipherError, UnicodeDecodeError):
            log.error(
                "A stored provider API key could not be decrypted.",
                extra={
                    "operation": "llm_credential_decrypt",
                    "provider": provider.value,
                    "key_version": row.sealed.key_version,
                    "own_key": owner_user_id is not None,
                },
            )
            metrics.record_llm_credential_decrypt_failure(provider=provider.value)
            raise CredentialDecryptError(
                provider=provider.value,
                key_version=row.sealed.key_version,
                own_key=owner_user_id is not None,
            ) from None

    def _global_is_stale(self) -> bool:
        return (
            self._global_stale
            or self._global_loaded_at is None
            or self._clock() - self._global_loaded_at >= self._ttl
        )

    async def _load_global(self) -> dict[str, _SealedRow]:
        if not self._global_is_stale():
            return self._global
        async with self._lock:
            if not self._global_is_stale():
                return self._global
            try:
                async with self._session_factory() as session:
                    rows = await LLMProviderSettingRepository(session=session).list_for(None)
            except Exception as exc:
                self._read_failed(exc, scope=GLOBAL_OWNER)
                # Try again after the TTL, not on every call before then.
                self._global_loaded_at = self._clock()
                self._global_stale = False
                return self._global
            self._replace_global(rows)
        return self._global

    async def _user_row(self, user_id: str, provider: LLMProviderEnum) -> _SealedRow | None:
        key = (user_id, provider.value)
        entry = self._users.get(key)
        if entry is not None and self._clock() - entry.loaded_at < self._ttl:
            return entry.row
        try:
            async with self._session_factory() as session:
                row = await LLMProviderSettingRepository(session=session).get(
                    owner_user_id=user_id, provider=provider.value
                )
        except Exception as exc:
            self._read_failed(exc, scope="user")
            last = entry.row if entry is not None else None
            self._users[key] = _UserEntry(row=last, loaded_at=self._clock())
            return last
        sealed = _sealed_row(row) if row is not None else None
        self._users[key] = _UserEntry(row=sealed, loaded_at=self._clock())
        return sealed

    def _read_failed(self, exc: Exception, *, scope: str) -> None:
        log.warning(
            "Provider credentials could not be read; using the last rows read.",
            extra={
                "operation": "llm_credentials_refresh",
                "scope": scope,
                "error_type": type(exc).__name__,
            },
        )

    def _replace_global(self, rows: Iterable[LLMProviderSetting]) -> None:
        self._global = {row.provider: _sealed_row(row) for row in rows}
        self._global_loaded_at = self._clock()
        self._global_stale = False
