"""
Provider API credentials: the port the LLM clients read their key through.

The key is fetched on every call and never kept by a client. The store
behind this port (adapters/credentials/encrypted_store.py, built in
wiring/factories/llm_resolver.py) reads it from the database, where it is
stored encrypted, or else from the provider's env var. Nothing here
decrypts or touches I/O: types only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import SecretStr

from core.enums import LLMProviderEnum
from core.exceptions.credentials import CredentialDecryptError, LLMCredentialMissingError

# A key sent from the admin UI is encrypted in the browser as the JSON
# {"provider", "api_key", "iat"} (iat: Unix seconds). The server refuses it
# when ``provider`` isn't the one the request names, or ``iat`` is older
# than this or more than TRANSPORT_MAX_SKEW_SECONDS ahead: RSA-OAEP has no
# associated data, so this binds a ciphertext to its intent and limits a
# replay of it.
TRANSPORT_MAX_AGE_SECONDS = 300
TRANSPORT_MAX_SKEW_SECONDS = 60
# How long a provider key test (GET the provider's models) may take.
PROVIDER_PROBE_TIMEOUT_SECONDS = 10.0


class ProviderProbeErrorEnum(StrEnum):
    """Why a provider key test failed. Never the provider's own error text."""

    CREDENTIAL_MISSING = "LLM_CREDENTIAL_MISSING"
    AUTH_FAILED = "PROVIDER_AUTH_FAILED"
    RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    TIMEOUT = "PROVIDER_TIMEOUT"
    UNREACHABLE = "PROVIDER_UNREACHABLE"
    ERROR = "PROVIDER_ERROR"


@dataclass(frozen=True, slots=True)
class ProviderProbeResult:
    ok: bool
    latency_ms: int
    error_code: ProviderProbeErrorEnum | None = None


class CredentialSourceEnum(StrEnum):
    """Where a global key comes from (the admin view): stored wins over env."""

    DB = "db"
    ENV = "env"
    NONE = "none"


class KeySourceEnum(StrEnum):
    """
    Whose key a call used: the user's own (bring your own key), the global
    stored one, the env var, or none (the local provider takes no key).
    Every client call notes one (LLMClient tests), so a recorded None only
    comes from a caller that isn't an LLM client. Recorded per call
    (llm_call_token_usage); a call on the user's own key doesn't count
    toward their quota.
    """

    USER = "user"
    GLOBAL = "global"
    ENV = "env"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ResolvedApiKey:
    """One call's key, decrypted now, and whose it is. Never kept."""

    key: SecretStr
    source: KeySourceEnum

    def __repr__(self) -> str:
        return f"ResolvedApiKey(source={self.source.value})"


@dataclass(frozen=True, slots=True)
class CredentialStatus:
    """A global key's state, as the admin sees it: never the key itself."""

    provider: LLMProviderEnum
    source: CredentialSourceEnum
    # The last 4 characters, for a stored key only.
    fingerprint: str | None = None
    updated_at: datetime | None = None
    # The stored row's version (0: no row), for optimistic writes.
    version: int = 0

    @property
    def configured(self) -> bool:
        return self.source is not CredentialSourceEnum.NONE


@dataclass(frozen=True, slots=True)
class UserKeyStatus:
    """A user's own key for one provider, as that user (or an admin) sees it."""

    provider: LLMProviderEnum
    has_own_key: bool
    # A global stored key or an env key exists to fall back to.
    global_available: bool
    fingerprint: str | None = None
    updated_at: datetime | None = None
    version: int = 0


class CredentialStore(Protocol):
    async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
        """
        The provider's key for one call, decrypted now (never cached): the
        request user's own key (while llm.user_api_keys_enabled, and not
        inside without_user_keys()), else the global stored key, else env.
        Raises LLMCredentialMissingError when there is none, and
        CredentialDecryptError when the stored one can't be decrypted.
        """
        ...

    def invalidate(self, payload: str | None = None) -> None:
        """Drop cached rows: one "owner:provider" notification, or all with None."""
        ...


# -- per call: whose key, and the global-key retry ------------------------------------


@dataclass(slots=True)
class KeyUse:
    """The key source of the call in flight, noted by the client that read it."""

    source: KeySourceEnum | None = None


_key_use: ContextVar[KeyUse | None] = ContextVar("llm_key_use", default=None)
_user_keys_suppressed: ContextVar[bool] = ContextVar("llm_user_keys_suppressed", default=False)


@contextmanager
def record_key_use() -> Iterator[KeyUse]:
    """Around one call attempt (LLMClient.generate): collects its key source."""

    use = KeyUse()
    token = _key_use.set(use)
    try:
        yield use
    finally:
        _key_use.reset(token)


def note_key_source(source: KeySourceEnum) -> None:
    """Called by a hosted client once it has its key; a no-op outside a call."""

    use = _key_use.get()
    if use is not None:
        use.source = source


async def read_api_key(store: CredentialStore, provider: LLMProviderEnum) -> SecretStr:
    """
    A hosted client's key for one call, with its source noted for the
    call's usage record on every outcome: the key's own source; the
    owner's when a stored key won't decrypt; none when there is no key.
    So an LLM client never records a call without a key_source.
    """

    try:
        resolved = await store.get_api_key(provider)
    except CredentialDecryptError as exc:
        note_key_source(KeySourceEnum.USER if exc.own_key else KeySourceEnum.GLOBAL)
        raise
    except LLMCredentialMissingError:
        note_key_source(KeySourceEnum.NONE)
        raise
    note_key_source(resolved.source)
    return resolved.key


@contextmanager
def without_user_keys() -> Iterator[None]:
    """
    Calls inside use the global key (then env), never the user's own: an
    internal call's retry after the user's key was refused.
    """

    token = _user_keys_suppressed.set(True)
    try:
        yield
    finally:
        _user_keys_suppressed.reset(token)


def user_keys_suppressed() -> bool:
    return _user_keys_suppressed.get()
