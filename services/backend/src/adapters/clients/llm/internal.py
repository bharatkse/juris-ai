"""
The client for internal calls: the judges (harmful content, groundedness,
evidence coverage), the prompt-attack classifier's local stand-in,
conversation summarization and memory extraction. None of these is a user's
LLM role; they ran on Groq only (review R17).

Each call goes to Groq when Groq has a usable key (stored and opening, or the
env var; CredentialStore.key_status, no provider call), else straight to the
local model. A Groq call that can't be answered (FAILOVER_ERRORS, or the key
refused or missing at call time) is repeated once on the local model. When
the local model fails too, its error is raised: the caller decides, and the
safety checks fail the turn rather than let it through.

On the local model the request's model override is cleared (a Groq model
name means nothing to Ollama, which uses its configured model) and the local
client's own timeouts apply. ``route()`` tells a caller which client a call
would start on, for a cache key that names the model that answers.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.failover import FAILOVER_ERRORS
from adapters.observability.logger import get_logger
from core.credentials import CredentialStore
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO, LLMStreamChunkDTO
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientAuthenticationError, ClientError
from core.exceptions.credentials import LLMCredentialMissingError

log = get_logger(__name__)

# Groq couldn't answer this call: unavailable, or its key is missing, can't be
# opened (LLMCredentialMissingError covers CredentialDecryptError) or refused.
LOCAL_FALLBACK_ERRORS: tuple[type[ClientError], ...] = (
    *FAILOVER_ERRORS,
    LLMCredentialMissingError,
    ClientAuthenticationError,
)


class InternalLLMClient(LLMClient):
    """Groq when it has a usable key, else (or when Groq can't answer) local."""

    def __init__(self, *, groq: LLMClient, local: LLMClient, keys: CredentialStore) -> None:
        self._groq = groq
        self._local = local
        self._keys = keys

    @property
    def provider(self) -> str:
        return self._groq.provider

    @property
    def model(self) -> str:
        return self._groq.model

    @property
    def sends_response_schema(self) -> bool:
        return self._groq.sends_response_schema

    async def route(self) -> LLMClient:
        """The client a call starts on: Groq with a usable key, else local."""

        status = await self._keys.key_status(LLMProviderEnum.GROQ)
        return self._groq if status.usable else self._local

    def model_on(self, client: LLMClient, requested: str | None) -> str:
        """The model ``client`` answers a request for ``requested`` with."""

        if client is self._local or requested is None:
            return client.model
        return requested

    async def generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        """
        Overrides generate(), not _generate(): each underlying client's own
        generate() records the call (metrics, usage) under its real provider.
        """

        if await self.route() is self._local:
            return await self._local.generate(request=self._for_local(request))
        try:
            return await self._groq.generate(request=request)
        except LOCAL_FALLBACK_ERRORS as exc:
            log.warning(
                "Internal LLM call failed on Groq; repeating it on the local model.",
                extra={"operation": "internal_llm_fallback", "error_type": type(exc).__name__},
            )
            return await self._local.generate(request=self._for_local(request))

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        # Unused: generate() is overridden. Kept for the abstract contract.
        return await self.generate(request=request)

    async def stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        # Internal calls never stream; whole responses only.
        response = await self.generate(request=request)
        yield LLMStreamChunkDTO(
            content=response.content, is_final=True, finish_reason=response.finish_reason
        )

    @staticmethod
    def _for_local(request: LLMRequestDTO) -> LLMRequestDTO:
        return replace(request, inference=replace(request.inference, model=None))
