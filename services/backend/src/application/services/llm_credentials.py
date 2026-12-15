"""
Provider API keys: set, delete and test them, and serve the transport key
the browser encrypts them to. A key has an owner: None for the global key
(admins, /admin/settings/llm), or a user for their own key
(/me/settings/llm). Admins may list and revoke users' keys, never read them.

- A key arrives encrypted in the browser (RSA-OAEP, TransportKeyring) as
  {"provider", "api_key", "iat"}. It is decrypted here only to be sealed
  for storage (AES-256-GCM under its row's "<owner>:<provider>" scope,
  EncryptedCredentialStore.seal) at once; the plaintext is a local of
  ``set()``, never stored on an object, logged, cached or returned.
  Responses carry the status only (last 4 characters, version).
- Owns its transaction: the row, its audit row (owner, actor, provider,
  action, last 4, request id) and the llm_credentials_changed notification
  commit together; then this worker's cached row is dropped (other workers
  on the notification).
- Writes share the settings write limit (WriteRateLimiter); key tests have
  their own, and are bounded by PROVIDER_PROBE_TIMEOUT_SECONDS. A test
  never returns the provider's error text, only an error code.
- Authorization (manage_settings for the global key and revocation; the
  llm.user_api_keys_enabled flag for a user's own) is checked by the API
  dependency and UserLLMSettingsService.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import (
    LLMProviderSettingRepository,
    LLMProviderSettingsAuditLogRepository,
    UserKeyRow,
    credential_scope,
)
from adapters.security.credential_crypto import (
    TRANSPORT_ALGORITHM,
    SealedCredential,
    TransportKeyring,
    open_transport_credential,
)
from application.services.base import BaseService
from application.services.system_settings import WriteRateLimiter, write_limiter
from core.credentials import (
    PROVIDER_PROBE_TIMEOUT_SECONDS,
    CredentialStatus,
    ProviderProbeErrorEnum,
    ProviderProbeResult,
    UserKeyStatus,
    without_user_keys,
)
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientError,
    ClientRateLimitError,
    ClientTimeoutError,
)
from core.exceptions.credentials import (
    LLMCredentialInUseError,
    LLMCredentialMissingError,
    LLMCredentialNotFoundError,
    LLMCredentialStorageUnconfiguredError,
    LLMCredentialVersionConflictError,
    LLMProviderInvalidError,
)

if TYPE_CHECKING:
    from pydantic import SecretStr
    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

# The providers that take an API key (local takes none).
KEYED_PROVIDERS: tuple[LLMProviderEnum, ...] = (LLMProviderEnum.GROQ, LLMProviderEnum.XAI)

# Key tests one admin may run per window: each is a real provider request.
PROBE_LIMIT = 10
PROBE_WINDOW_SECONDS = 60.0
probe_limiter = WriteRateLimiter(
    limit=PROBE_LIMIT, window_seconds=PROBE_WINDOW_SECONDS, what="key tests"
)


class CredentialWriteStore(Protocol):
    """What this service needs from EncryptedCredentialStore."""

    @property
    def can_store(self) -> bool: ...

    def has_env_key(self, provider: LLMProviderEnum) -> bool: ...

    async def global_available(self, provider: LLMProviderEnum) -> bool: ...

    def seal(
        self, owner_user_id: str | None, provider: LLMProviderEnum, api_key: SecretStr
    ) -> SealedCredential: ...

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus: ...

    async def user_status(self, user_id: str, provider: LLMProviderEnum) -> UserKeyStatus: ...

    def invalidate(self, payload: str | None = None) -> None: ...


class ProviderProber(Protocol):
    """Checks a provider's current key with a call that uses no tokens."""

    async def probe(self, provider: LLMProviderEnum) -> None: ...


@dataclass(frozen=True, slots=True)
class TransportKeyView:
    kid: str
    alg: str
    public_key_jwk: dict[str, Any]


def keyed_provider(name: str) -> LLMProviderEnum:
    """The provider a path names, if it takes an API key; 422 otherwise."""

    try:
        provider = LLMProviderEnum(name)
    except ValueError:
        raise LLMProviderInvalidError(provider=name) from None
    if provider not in KEYED_PROVIDERS:
        raise LLMProviderInvalidError(provider=name)
    return provider


def _probe_error(exc: BaseException) -> ProviderProbeErrorEnum:
    # LLMCredentialMissingError is a ClientError: check it first.
    if isinstance(exc, LLMCredentialMissingError):
        return ProviderProbeErrorEnum.CREDENTIAL_MISSING
    if isinstance(exc, ClientAuthenticationError | ClientAuthorizationError):
        return ProviderProbeErrorEnum.AUTH_FAILED
    if isinstance(exc, ClientRateLimitError):
        return ProviderProbeErrorEnum.RATE_LIMITED
    if isinstance(exc, ClientTimeoutError | TimeoutError):
        return ProviderProbeErrorEnum.TIMEOUT
    if isinstance(exc, ClientConnectionError):
        return ProviderProbeErrorEnum.UNREACHABLE
    return ProviderProbeErrorEnum.ERROR


class LLMCredentialService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        store: CredentialWriteStore,
        transport: TransportKeyring | None,
        prober: ProviderProber,
        providers_in_use: Callable[[], set[LLMProviderEnum]],
        limiter: WriteRateLimiter = write_limiter,
        test_limiter: WriteRateLimiter = probe_limiter,
        clock: Callable[[], float] = time.time,
        probe_timeout_seconds: float = PROVIDER_PROBE_TIMEOUT_SECONDS,
    ) -> None:
        super().__init__(session)
        self._store = store
        self._transport = transport
        self._prober = prober
        self._providers_in_use = providers_in_use
        self._limiter = limiter
        self._test_limiter = test_limiter
        self._clock = clock
        self._probe_timeout = probe_timeout_seconds
        self._repository = LLMProviderSettingRepository(session=session)
        self._audit = LLMProviderSettingsAuditLogRepository(session=session)

    # -- reads ---------------------------------------------------------------

    def transport_key(self) -> TransportKeyView:
        transport = self._writable_transport()
        return TransportKeyView(
            kid=transport.current_kid,
            alg=TRANSPORT_ALGORITHM,
            public_key_jwk=transport.public_jwk(),
        )

    async def providers(self) -> list[CredentialStatus]:
        """The global keys' state."""

        return [await self._store.status(provider) for provider in KEYED_PROVIDERS]

    async def global_status(self, provider: str) -> CredentialStatus:
        return await self._store.status(keyed_provider(provider))

    async def user_providers(self, user_id: str) -> list[UserKeyStatus]:
        """A user's own keys' state, and whether a global/env key backs each."""

        return [await self._store.user_status(user_id, provider) for provider in KEYED_PROVIDERS]

    async def user_keys(self, *, offset: int, limit: int) -> tuple[list[UserKeyRow], int]:
        """Users' own keys for an admin: who, which provider, last 4. No key material."""

        return await self._repository.list_user_keys(offset=offset, limit=limit)

    # -- writes --------------------------------------------------------------

    async def set(
        self,
        *,
        provider: str,
        kid: str,
        ciphertext_b64: str,
        expected_version: int,
        owner_user_id: str | None,
        actor_user_id: str,
        request_id: str | None,
    ) -> None:
        """
        Store a key sent from the UI as ``owner_user_id``'s (None: the
        global key), replacing the one stored.
        """

        target = keyed_provider(provider)
        transport = self._writable_transport()
        self._limiter.check(actor_user_id)

        api_key = open_transport_credential(
            transport,
            kid=kid,
            ciphertext_b64=ciphertext_b64,
            provider=target.value,
            now=self._clock(),
        )
        sealed = self._store.seal(owner_user_id, target, api_key)
        fingerprint = api_key.get_secret_value()[-4:]
        del api_key

        version = await self._repository.write(
            owner_user_id=owner_user_id,
            provider=target.value,
            sealed=sealed,
            fingerprint=fingerprint,
            expected_version=expected_version,
            updated_by=actor_user_id,
        )
        if version is None:
            await self._conflict(owner_user_id, target, expected_version)
        await self._record(
            owner_user_id,
            target,
            action="set",
            fingerprint=fingerprint,
            actor_user_id=actor_user_id,
            request_id=request_id,
        )

    async def delete(
        self,
        *,
        provider: str,
        expected_version: int,
        owner_user_id: str | None,
        actor_user_id: str,
        request_id: str | None,
    ) -> None:
        """
        Remove a stored key, the global one (``owner_user_id`` None) or a
        user's own.

        Refused (409 LLM_CREDENTIAL_IN_USE) when the provider is in use (the
        global roles, the judges, the planner's failover) and nothing would
        be left to call it with: for the global key, no env key; for a
        user's, no global or env key. A user's role that named the provider
        isn't a reason: their turns fall back to the global role
        (resolve_user_role, NO_KEY), which this check covers.
        """

        target = keyed_provider(provider)
        self._limiter.check(actor_user_id)
        if target in self._providers_in_use():
            fallback = (
                self._store.has_env_key(target)
                if owner_user_id is None
                else await self._store.global_available(target)
            )
            if not fallback:
                raise LLMCredentialInUseError(provider=target.value)
        await self._remove(
            target,
            owner_user_id=owner_user_id,
            expected_version=expected_version,
            actor_user_id=actor_user_id,
            request_id=request_id,
        )

    async def revoke(
        self, *, provider: str, owner_user_id: str, actor_user_id: str, request_id: str | None
    ) -> None:
        """
        An admin removes a user's own key (incident response): any version,
        never refused as in use (the user's calls fall back to the global
        key, or fail if there is none). Audited with the admin as actor.
        """

        target = keyed_provider(provider)
        self._limiter.check(actor_user_id)
        await self._remove(
            target,
            owner_user_id=owner_user_id,
            expected_version=None,
            actor_user_id=actor_user_id,
            request_id=request_id,
        )

    async def _remove(
        self,
        target: LLMProviderEnum,
        *,
        owner_user_id: str | None,
        expected_version: int | None,
        actor_user_id: str,
        request_id: str | None,
    ) -> None:
        fingerprint = await self._repository.remove(
            owner_user_id=owner_user_id,
            provider=target.value,
            expected_version=expected_version,
        )
        if fingerprint is None and expected_version is None:
            raise LLMCredentialNotFoundError(provider=target.value)
        if fingerprint is None:
            await self._conflict(owner_user_id, target, expected_version or 0)
        await self._record(
            owner_user_id,
            target,
            action="delete",
            fingerprint=fingerprint,
            actor_user_id=actor_user_id,
            request_id=request_id,
        )

    # -- key test --------------------------------------------------------------

    async def test(
        self, *, provider: str, user_id: str, own_key: bool = False
    ) -> ProviderProbeResult:
        """
        Check a key with a call that uses no tokens. Saves nothing.
        ``own_key``: the key the user's calls resolve to (their own, else
        global, else env); otherwise the global key (else env), even for an
        admin who has a key of their own.
        """

        target = keyed_provider(provider)
        self._test_limiter.check(user_id)
        started = time.monotonic()
        error: ProviderProbeErrorEnum | None = None
        try:
            async with asyncio.timeout(self._probe_timeout):
                if own_key:
                    await self._prober.probe(target)
                else:
                    with without_user_keys():
                        await self._prober.probe(target)
        except (ClientError, TimeoutError) as exc:
            error = _probe_error(exc)
        latency_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "Provider key tested.",
            extra={
                "operation": "llm_credential_test",
                "provider": target.value,
                "ok": error is None,
                "error_code": error,
                "latency_ms": latency_ms,
                "user_id": user_id,
            },
        )
        return ProviderProbeResult(ok=error is None, latency_ms=latency_ms, error_code=error)

    # -- internals -------------------------------------------------------------

    def _writable_transport(self) -> TransportKeyring:
        """The transport keyring, when keys can be both received and stored."""

        if self._transport is None or not self._store.can_store:
            raise LLMCredentialStorageUnconfiguredError()
        return self._transport

    async def _conflict(
        self, owner_user_id: str | None, provider: LLMProviderEnum, expected_version: int
    ) -> NoReturn:
        await self.session.rollback()
        row = await self._repository.get(owner_user_id=owner_user_id, provider=provider.value)
        raise LLMCredentialVersionConflictError(
            provider=provider.value,
            expected=expected_version,
            current=row.version if row is not None else 0,
        )

    async def _record(
        self,
        owner_user_id: str | None,
        provider: LLMProviderEnum,
        *,
        action: str,
        fingerprint: str | None,
        actor_user_id: str,
        request_id: str | None,
    ) -> None:
        """Audit and announce the write, commit them together, drop the cache."""

        await self._audit.add(
            owner_user_id=owner_user_id,
            actor_user_id=actor_user_id,
            provider=provider.value,
            action=action,
            api_key_fingerprint=fingerprint,
            request_id=request_id,
        )
        await self._repository.notify_changed(owner_user_id=owner_user_id, provider=provider.value)
        await self.session.commit()
        self._store.invalidate(credential_scope(owner_user_id, provider.value))
        logger.info(
            "Provider API key changed.",
            extra={
                "operation": "llm_credential_write",
                "action": action,
                "provider": provider.value,
                "owner": owner_user_id or "global",
                "fingerprint": fingerprint,
                "changed_by": actor_user_id,
                "request_id": request_id,
            },
        )
