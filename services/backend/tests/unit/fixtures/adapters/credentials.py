"""
A CredentialStore for client tests: fixed keys in memory, counting reads.

``user_keys``: the signed-in user's own keys, served (source user) when the
request context has a user and the call isn't inside
core.credentials.without_user_keys(), as EncryptedCredentialStore does;
otherwise ``keys`` (source global).
"""

from __future__ import annotations

from pydantic import SecretStr

from core.credentials import (
    CredentialSourceEnum,
    CredentialStatus,
    KeySourceEnum,
    ResolvedApiKey,
    user_keys_suppressed,
)
from core.enums import LLMProviderEnum
from core.exceptions.credentials import LLMCredentialMissingError
from core.request_context import current_request_context


class StaticCredentialStore:
    def __init__(
        self,
        keys: dict[LLMProviderEnum, str] | None = None,
        *,
        user_keys: dict[LLMProviderEnum, str] | None = None,
    ) -> None:
        self.keys = dict(keys or {})
        self.user_keys = dict(user_keys or {})
        self.reads = 0

    async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
        self.reads += 1
        context = current_request_context()
        signed_in = context is not None and context.user_id is not None
        if signed_in and provider in self.user_keys and not user_keys_suppressed():
            return ResolvedApiKey(
                key=SecretStr(self.user_keys[provider]), source=KeySourceEnum.USER
            )
        if provider not in self.keys:
            raise LLMCredentialMissingError(provider=provider.value)
        return ResolvedApiKey(key=SecretStr(self.keys[provider]), source=KeySourceEnum.GLOBAL)

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus:
        source = CredentialSourceEnum.DB if provider in self.keys else CredentialSourceEnum.NONE
        return CredentialStatus(provider=provider, source=source)

    def invalidate(self, payload: str | None = None) -> None:
        return None
