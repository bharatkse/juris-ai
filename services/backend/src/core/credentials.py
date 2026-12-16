"""
Provider API credentials: the port the LLM clients read their key through.

The key is fetched on every call and never kept by a client. The store
behind this port (adapters/credentials/encrypted_store.py, built in
wiring/factories/llm_resolver.py) reads the provider's shared key from the
database, where it is stored encrypted, or else from the provider's env var.
Nothing here decrypts or touches I/O: types only.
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
from core.llm_models import KeyStatusEnum

# A key sent from the UI is encrypted in the browser (ECIES, P-256) as the
# JSON {"provider", "api_key", "iat"} (iat: Unix seconds). The server refuses
# it when ``provider`` isn't the one the request names, or ``iat`` is older
# than this or more than TRANSPORT_MAX_SKEW_SECONDS ahead: this binds a
# ciphertext to its intent and limits a replay of it.
TRANSPORT_MAX_AGE_SECONDS = 300
TRANSPORT_MAX_SKEW_SECONDS = 60


class KeySourceEnum(StrEnum):
    """
    Which key a call used: the stored shared one, the env var, or none (the
    local provider takes no key). Every client call notes one (LLMClient
    tests). Recorded per call (llm_call_token_usage.key_source).
    """

    GLOBAL = "global"
    ENV = "env"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ResolvedApiKey:
    """One call's key, decrypted now, and where it came from. Never kept."""

    key: SecretStr
    source: KeySourceEnum

    def __repr__(self) -> str:
        return f"ResolvedApiKey(source={self.source.value})"


@dataclass(frozen=True, slots=True)
class ProviderKeyStatus:
    """A provider's shared key as everyone sees it: never the key itself."""

    provider: LLMProviderEnum
    key_status: KeyStatusEnum
    # Set for a stored key only: its last 4 characters and when it was set.
    fingerprint: str | None = None
    updated_at: datetime | None = None
    # The env var backs the provider (and no stored key overrides it).
    from_env: bool = False

    @property
    def usable(self) -> bool:
        return self.key_status is KeyStatusEnum.READY


class CredentialStore(Protocol):
    async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
        """
        The provider's key for one call, decrypted now (never cached): the
        stored shared key, else the env var. Raises LLMCredentialMissingError
        when there is none, and CredentialDecryptError when the stored one
        can't be opened (key_invalid).
        """
        ...

    async def key_status(self, provider: LLMProviderEnum) -> ProviderKeyStatus:
        """The provider's key state, from the database and env only: no provider call."""
        ...

    def invalidate(self, payload: str | None = None) -> None:
        """Drop cached rows: one provider's notification, or all with None."""
        ...


# -- per call: which key -----------------------------------------------------------


@dataclass(slots=True)
class KeyUse:
    """The key source of the call in flight, noted by the client that read it."""

    source: KeySourceEnum | None = None


_key_use: ContextVar[KeyUse | None] = ContextVar("llm_key_use", default=None)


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
    call's usage record on every outcome: the key's own source; global when
    a stored key won't open; none when there is no key. So an LLM client
    never records a call without a key_source.
    """

    try:
        resolved = await store.get_api_key(provider)
    except CredentialDecryptError:
        note_key_source(KeySourceEnum.GLOBAL)
        raise
    except LLMCredentialMissingError:
        note_key_source(KeySourceEnum.NONE)
        raise
    note_key_source(resolved.source)
    return resolved.key
