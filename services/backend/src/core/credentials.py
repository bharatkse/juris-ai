"""
Provider API credentials: the port the LLM clients read their key through.

The key is fetched on every call and never kept by a client. The store
behind this port (adapters/credentials/encrypted_store.py, built in
wiring/factories/llm_resolver.py) reads it from the database, where it is
stored encrypted, or else from the provider's env var. Nothing here
decrypts or touches I/O: types only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import SecretStr

from core.enums import LLMProviderEnum


class CredentialSourceEnum(StrEnum):
    """Where a provider's key comes from: the database wins over env."""

    DB = "db"
    ENV = "env"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class CredentialStatus:
    """What may be shown about a provider's key: never the key itself."""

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


class CredentialStore(Protocol):
    async def get_api_key(self, provider: LLMProviderEnum) -> SecretStr:
        """
        The provider's key for one call, decrypted now (never cached).
        Raises LLMCredentialMissingError when there is none, and
        CredentialDecryptError when the stored one can't be decrypted.
        """
        ...

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus:
        """Where the key comes from, without decrypting it."""
        ...

    def invalidate(self, provider: str | None = None) -> None:
        """Drop cached rows (one provider, or all with None)."""
        ...
