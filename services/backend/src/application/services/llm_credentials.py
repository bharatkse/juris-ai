"""
Provider API keys, one shared key per provider (/settings/llm): list the
providers with their key state, set, remove and test a key, and serve the
key the browser encrypts to. Authorization (manage_settings, open to every
signed-in user while SETTINGS_OPEN_TO_ALL_USERS) is the API dependency's.

- A key arrives encrypted in the browser (ECIES, TransportKey) as
  {"provider", "api_key", "iat"}. It is decrypted here only to be sealed for
  storage (AES-256-GCM, EncryptedCredentialStore.seal) at once; the
  plaintext is a local of ``set()``, never stored on an object, logged,
  cached or returned. Responses carry the status only (last 4 characters).
- A key set or replaced starts a model-list sync of the provider in the
  background (LLMModelSyncService, ``on_key_set``). A removed key changes no
  model: the role resolution sees the key gone and falls back.
- Owns its transaction: the row, its audit row (provider, action, last 4,
  actor, request id) and the llm_credentials_changed notification commit
  together; then this worker's cache is dropped (other workers on the
  notification).
- Writes share the settings write limit (WriteRateLimiter); key tests have
  their own, and are bounded by the provider's check_timeout_s. A test never returns
  the provider's error text, only an error code.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import (
    LLMProviderSettingRepository,
    LLMProviderSettingsAuditLogRepository,
)
from adapters.security.credential_crypto import (
    TRANSPORT_ALGORITHM,
    SealedCredential,
    TransportEnvelope,
    TransportKey,
    open_transport_credential,
)
from application.services.base import BaseService
from application.services.system_settings import WriteRateLimiter, write_limiter
from config.llm_providers import LLMProviderInfo
from core.credentials import ProviderKeyStatus
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientError,
    ClientInvalidResponseError,
    ClientRateLimitError,
    ClientTimeoutError,
)
from core.exceptions.credentials import (
    LLMCredentialMissingError,
    LLMKeyEntryDisabledError,
    LLMProviderInvalidError,
)
from core.llm_models import ListedModel, ModelCheckErrorEnum

if TYPE_CHECKING:
    from pydantic import SecretStr
    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

# Key tests one user may run per window: each is a real provider request.
KEY_TEST_LIMIT = 10
KEY_TEST_WINDOW_SECONDS = 60.0
key_test_limiter = WriteRateLimiter(
    limit=KEY_TEST_LIMIT, window_seconds=KEY_TEST_WINDOW_SECONDS, what="key tests"
)


class CredentialWriteStore(Protocol):
    """What this service needs from EncryptedCredentialStore."""

    def seal(self, provider: LLMProviderEnum, api_key: SecretStr) -> SealedCredential: ...

    async def key_status(self, provider: LLMProviderEnum) -> ProviderKeyStatus: ...

    def invalidate(self, payload: str | None = None) -> None: ...


class KeyLister(Protocol):
    """Lists a provider's models with its current key (no tokens used)."""

    async def list_models(self, provider: LLMProviderEnum) -> list[ListedModel]: ...


@dataclass(frozen=True, slots=True)
class TransportKeyView:
    kid: str
    alg: str
    public_key_jwk: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ProviderView:
    provider: str
    info: LLMProviderInfo
    # None for a provider that takes no key (local).
    key: ProviderKeyStatus | None


@dataclass(frozen=True, slots=True)
class KeyTestResult:
    ok: bool
    latency_ms: int
    error_code: ModelCheckErrorEnum | None = None


def keyed_provider(name: str, providers: dict[str, LLMProviderInfo]) -> LLMProviderEnum:
    """The provider a path names, if it takes an API key; 422 otherwise."""

    info = providers.get(name)
    if info is None or not info.needs_key:
        raise LLMProviderInvalidError(provider=name)
    return LLMProviderEnum(name)


def check_error(exc: BaseException) -> ModelCheckErrorEnum:
    """A provider failure as a check code: never its text."""

    if isinstance(
        exc, LLMCredentialMissingError | ClientAuthenticationError | ClientAuthorizationError
    ):
        return ModelCheckErrorEnum.AUTH_FAILED
    if isinstance(exc, ClientRateLimitError):
        return ModelCheckErrorEnum.RATE_LIMITED
    if isinstance(exc, ClientTimeoutError | TimeoutError):
        return ModelCheckErrorEnum.TIMEOUT
    if isinstance(exc, ClientInvalidResponseError):
        return ModelCheckErrorEnum.STRUCTURED_OUTPUT_UNSUPPORTED
    return ModelCheckErrorEnum.PROVIDER_ERROR


class LLMCredentialService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        store: CredentialWriteStore,
        transport: TransportKey,
        lister: KeyLister,
        providers: dict[str, LLMProviderInfo],
        limiter: WriteRateLimiter = write_limiter,
        test_limiter: WriteRateLimiter = key_test_limiter,
        clock: Callable[[], float] = time.time,
        on_key_set: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(session)
        self._store = store
        self._transport = transport
        self._lister = lister
        self._providers = providers
        self._limiter = limiter
        self._test_limiter = test_limiter
        self._clock = clock
        self._on_key_set = on_key_set
        self._repository = LLMProviderSettingRepository(session=session)
        self._audit = LLMProviderSettingsAuditLogRepository(session=session)

    # -- reads ---------------------------------------------------------------

    def transport_key(self) -> TransportKeyView:
        return TransportKeyView(
            kid=self._transport.kid,
            alg=TRANSPORT_ALGORITHM,
            public_key_jwk=self._transport.public_jwk(),
        )

    async def providers(self) -> list[ProviderView]:
        """Every provider, with its shared key's state (no provider calls)."""

        views = []
        for name, info in self._providers.items():
            key = await self._store.key_status(LLMProviderEnum(name)) if info.needs_key else None
            views.append(ProviderView(provider=name, info=info, key=key))
        return views

    async def provider(self, name: str) -> ProviderView:
        target = keyed_provider(name, self._providers)
        return ProviderView(
            provider=name,
            info=self._providers[name],
            key=await self._store.key_status(target),
        )

    # -- writes --------------------------------------------------------------

    async def set(
        self,
        *,
        provider: str,
        envelope: TransportEnvelope,
        actor_user_id: str,
        request_id: str | None,
    ) -> ProviderView:
        """Store a key sent from the UI as the provider's shared key, replacing any."""

        target = keyed_provider(provider, self._providers)
        if not self._providers[provider].key_entry:
            raise LLMKeyEntryDisabledError(provider=provider)
        self._limiter.check(actor_user_id)
        api_key = open_transport_credential(
            self._transport, envelope=envelope, provider=target.value, now=self._clock()
        )
        sealed = self._store.seal(target, api_key)
        fingerprint = api_key.get_secret_value()[-4:]
        del api_key

        await self._repository.put(
            provider=target.value, sealed=sealed, fingerprint=fingerprint, updated_by=actor_user_id
        )
        await self._record(
            target,
            action="set",
            fingerprint=fingerprint,
            actor_user_id=actor_user_id,
            request_id=request_id,
        )
        if self._on_key_set is not None:
            self._on_key_set(target.value)
        return await self.provider(provider)

    async def delete(
        self, *, provider: str, actor_user_id: str, request_id: str | None
    ) -> ProviderView:
        """
        Remove the provider's stored key. Never refused: a role on the
        provider falls back at its next turn (the env var, if set, still
        backs the provider).
        """

        target = keyed_provider(provider, self._providers)
        self._limiter.check(actor_user_id)
        fingerprint = await self._repository.remove(provider=target.value)
        if fingerprint is not None:
            await self._record(
                target,
                action="delete",
                fingerprint=fingerprint,
                actor_user_id=actor_user_id,
                request_id=request_id,
            )
        return await self.provider(provider)

    # -- key test --------------------------------------------------------------

    async def test(self, *, provider: str, user_id: str) -> KeyTestResult:
        """List the provider's models with its current key. Saves nothing."""

        target = keyed_provider(provider, self._providers)
        self._test_limiter.check(user_id)
        started = time.monotonic()
        error: ModelCheckErrorEnum | None = None
        try:
            async with asyncio.timeout(self._providers[target.value].check_timeout_s):
                await self._lister.list_models(target)
        except (ClientError, TimeoutError) as exc:
            error = check_error(exc)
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
        return KeyTestResult(ok=error is None, latency_ms=latency_ms, error_code=error)

    # -- internals -------------------------------------------------------------

    async def _record(
        self,
        provider: LLMProviderEnum,
        *,
        action: str,
        fingerprint: str,
        actor_user_id: str,
        request_id: str | None,
    ) -> None:
        """Audit and announce the write, commit them together, drop the cache."""

        await self._audit.add(
            actor_user_id=actor_user_id,
            provider=provider.value,
            action=action,
            api_key_fingerprint=fingerprint,
            request_id=request_id,
        )
        await self._repository.notify_changed(provider=provider.value)
        await self.session.commit()
        self._store.invalidate(provider.value)
        logger.info(
            "Provider API key changed.",
            extra={
                "operation": "llm_credential_write",
                "action": action,
                "provider": provider.value,
                "fingerprint": fingerprint,
                "changed_by": actor_user_id,
                "request_id": request_id,
            },
        )
