"""
A CredentialStore for client tests: fixed shared keys in memory, counting
reads. ``invalid``: providers whose stored key can't be opened (key_invalid).
"""

from __future__ import annotations

from pydantic import SecretStr

from core.credentials import KeySourceEnum, ProviderKeyStatus, ResolvedApiKey
from core.enums import LLMProviderEnum
from core.exceptions.credentials import CredentialDecryptError, LLMCredentialMissingError
from core.llm_models import KeyStatusEnum


class StaticCredentialStore:
    def __init__(
        self,
        keys: dict[LLMProviderEnum, str] | None = None,
        *,
        invalid: set[LLMProviderEnum] | None = None,
    ) -> None:
        self.keys = dict(keys or {})
        self.invalid = set(invalid or ())
        self.reads = 0

    async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
        self.reads += 1
        if provider in self.invalid:
            raise CredentialDecryptError(provider=provider.value)
        if provider not in self.keys:
            raise LLMCredentialMissingError(provider=provider.value)
        return ResolvedApiKey(key=SecretStr(self.keys[provider]), source=KeySourceEnum.GLOBAL)

    async def key_status(self, provider: LLMProviderEnum) -> ProviderKeyStatus:
        if provider in self.invalid:
            status = KeyStatusEnum.INVALID
        elif provider in self.keys:
            status = KeyStatusEnum.READY
        else:
            status = KeyStatusEnum.NONE
        return ProviderKeyStatus(
            provider=provider,
            key_status=status,
            fingerprint=self.keys[provider][-4:] if provider in self.keys else None,
        )

    def has_env_key(self, provider: LLMProviderEnum) -> bool:
        return False

    def invalidate(self, payload: str | None = None) -> None:
        return None
