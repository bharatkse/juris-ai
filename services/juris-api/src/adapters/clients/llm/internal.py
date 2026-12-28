"""
The client for internal calls: the judges (harmful content, groundedness,
evidence coverage), the prompt-attack classifier's local stand-in,
conversation summarization and memory extraction. None of these is a user's
LLM role. The hosted provider is the spec's defaults.internal.provider.

Each call goes to it when it has a usable key (stored and opening, or the
env var; CredentialStore.key_status, no provider call), else straight to the
local model. A hosted call that can't be answered (FAILOVER_ERRORS, or the key
refused or missing at call time) is repeated once on the local model. When
the local model fails too, its error is raised: the caller decides, and the
safety checks fail the turn rather than let it through.

On the local model the request's model override is cleared (a hosted model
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
from core.exceptions.client import ClientAuthenticationError, ClientError
from core.exceptions.credentials import LLMCredentialMissingError

log = get_logger(__name__)

# The hosted provider couldn't answer this call: unavailable, or its key is missing, can't be
# opened (LLMCredentialMissingError covers CredentialDecryptError) or refused.
LOCAL_FALLBACK_ERRORS: tuple[type[ClientError], ...] = (
    *FAILOVER_ERRORS,
    LLMCredentialMissingError,
    ClientAuthenticationError,
)


class InternalLLMClient(LLMClient):
    """The hosted provider with a usable key, else (or when it can't answer) local."""

    def __init__(self, *, hosted: LLMClient, local: LLMClient, keys: CredentialStore) -> None:
        self._hosted = hosted
        self._local = local
        self._keys = keys

    @property
    def provider(self) -> str:
        return self._hosted.provider

    @property
    def model(self) -> str:
        return self._hosted.model

    @property
    def sends_response_schema(self) -> bool:
        return self._hosted.sends_response_schema

    async def route(self) -> LLMClient:
        """The client a call starts on: The hosted one with a usable key, else local."""

        status = await self._keys.key_status(self._hosted.provider)
        return self._hosted if status.usable else self._local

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
            return await self._hosted.generate(request=request)
        except LOCAL_FALLBACK_ERRORS as exc:
            log.warning(
                "Internal LLM call failed on the hosted provider; repeating it on the local model.",
                extra={
                    "operation": "internal_llm_fallback",
                    "provider": self._hosted.provider,
                    "error_type": type(exc).__name__,
                },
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
