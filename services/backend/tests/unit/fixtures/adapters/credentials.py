"""
A CredentialStore for client tests: fixed keys in memory, counting reads.
"""

from __future__ import annotations

from pydantic import SecretStr

from core.credentials import CredentialSourceEnum, CredentialStatus
from core.enums import LLMProviderEnum
from core.exceptions.credentials import LLMCredentialMissingError


class StaticCredentialStore:
    def __init__(self, keys: dict[LLMProviderEnum, str] | None = None) -> None:
        self.keys = dict(keys or {})
        self.reads = 0

    async def get_api_key(self, provider: LLMProviderEnum) -> SecretStr:
        self.reads += 1
        if provider not in self.keys:
            raise LLMCredentialMissingError(provider=provider.value)
        return SecretStr(self.keys[provider])

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus:
        source = CredentialSourceEnum.DB if provider in self.keys else CredentialSourceEnum.NONE
        return CredentialStatus(provider=provider, source=source)

    def invalidate(self, provider: str | None = None) -> None:
        return None
