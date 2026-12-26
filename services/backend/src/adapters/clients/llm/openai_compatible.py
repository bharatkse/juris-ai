"""
The adapter for any OpenAI-compatible chat completions API, driven by the
provider's spec alone: no provider is named here. What such APIs disagree on
is in OpenAICompatibleOptions and the spec (reasoning_effort_param,
structured_output, streaming).

Reasoning models: the answer is ``message.content``; a reasoning trace beside
it (``reasoning_content``) is never read, and stream chunks with no content
are skipped. No tool calling: LLMRequestDTO carries no tools (agents decide
through the decision schema, review A19).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterable
from dataclasses import replace
from typing import Any, ClassVar, Literal

import httpx
from pydantic import BaseModel, ConfigDict

from adapters.clients.llm.base import listed_model
from adapters.clients.llm.http_client import BaseLLMClient, int_or_none, response_schema
from adapters.clients.llm.registry import AdapterContext, register_adapter
from core.dto.clients.llm import (
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.exceptions.client import (
    ClientError,
    ClientProviderError,
    ClientRequestTooLargeError,
    ProviderErrorDetail,
)
from core.llm_models import ListedModel

# "... (TPM): Limit 8000, Requested 8882, ...": matched separately, the
# order isn't something to depend on.
_REQUESTED = re.compile(r"Requested\s+(\d+)")
_LIMIT = re.compile(r"Limit\s+(\d+)")


class OpenAICompatibleOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # The output cap's parameter.
    max_tokens_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    # Whether a stream's usage must be asked for (stream_options.include_usage).
    stream_include_usage: bool = True
    # Codes in a 400's body that mean the model's output didn't parse: a
    # sampling failure, tried again at once.
    retry_error_codes: tuple[str, ...] = ()
    # The error text gives the token cap ("Limit N, Requested M"): a 429 with
    # M over N is a request too large, never worth a retry.
    token_cap_in_error: bool = False
    # The API's path, added to a base URL that doesn't end with it (an env
    # var that holds the host alone).
    api_path: str = ""
    # Follow a redirect the provider answers with; httpx drops the key when
    # it leads to another host.
    follow_redirects: bool = False
    # Send a structured request's narrower response_schema (for agents, tool
    # names limited to the agent's own) instead of the response model's.
    send_response_schema: bool = False


def _token_numbers(text: str) -> tuple[int | None, int | None]:
    requested, limit = _REQUESTED.search(text), _LIMIT.search(text)
    return (
        int(requested.group(1)) if requested else None,
        int(limit.group(1)) if limit else None,
    )


def _usage(usage: Any) -> LLMTokenUsageDTO | None:
    if not isinstance(usage, dict):
        return None
    details = usage.get("completion_tokens_details")
    try:
        return LLMTokenUsageDTO(
            prompt_tokens=int(usage["prompt_tokens"]),
            completion_tokens=int(usage["completion_tokens"]),
            total_tokens=int(usage["total_tokens"]),
            reasoning_tokens=(
                int_or_none(details.get("reasoning_tokens")) if isinstance(details, dict) else None
            ),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _chunk_usage(chunk: dict[str, Any]) -> LLMTokenUsageDTO | None:
    """``usage``, or ``x_groq.usage`` as one provider sends it on the last chunk."""

    return _usage(chunk.get("usage")) or _usage((chunk.get("x_groq") or {}).get("usage"))


@register_adapter("openai_compatible")
class OpenAICompatibleClient(BaseLLMClient):
    options_model: ClassVar[type[BaseModel]] = OpenAICompatibleOptions
    completions_path = "/chat/completions"
    models_path = "/models"

    def __init__(self, context: AdapterContext) -> None:
        options = OpenAICompatibleOptions.model_validate(dict(context.options))
        base_url = context.base_url.rstrip("/")
        super().__init__(
            replace(context, base_url=base_url.removesuffix(options.api_path) + options.api_path)
        )
        self._options = options
        self._http.follow_redirects = options.follow_redirects
        self._sends_response_schema = self._options.send_response_schema

    def _body(self, request: LLMRequestDTO, *, stream: bool) -> dict[str, Any]:
        inference = request.inference
        body: dict[str, Any] = {
            "model": inference.model or self._model,
            "messages": [
                {"role": message.role.value, "content": message.content}
                for message in request.messages
            ],
            "temperature": inference.temperature,
        }
        if stream:
            body["stream"] = True
            if self._options.stream_include_usage:
                body["stream_options"] = {"include_usage": True}
        if inference.top_p is not None:
            body["top_p"] = inference.top_p
        if inference.max_output_tokens is not None:
            body[self._options.max_tokens_param] = inference.max_output_tokens
        if request.response_format is not None:
            body["response_format"] = request.response_format
            schema = response_schema(request)
            if self._context.spec.structured_output == "json_object" and schema is not None:
                body["response_format"] = {"type": "json_object"}
                body["messages"].append(
                    {
                        "role": "system",
                        "content": "Answer with one JSON object that fits this JSON Schema, "
                        f"and nothing else:\n{json.dumps(schema)}",
                    }
                )
        return body

    def _parse(self, payload: Any, *, requested_model: str) -> LLMResponseDTO:
        choice = payload["choices"][0]
        content = choice["message"]["content"]
        return LLMResponseDTO(
            content=content if isinstance(content, str) else "",
            provider=self.provider,
            model=payload.get("model") or requested_model,
            finish_reason=choice.get("finish_reason"),
            usage=_usage(payload.get("usage")),
            metadata={"id": payload.get("id")},
        )

    async def _parse_stream(self, events: AsyncIterator[Any]) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        The usage can come after the chunk with the finish_reason, in one
        with no choices, so the final chunk is held until the stream ends.
        """

        final: tuple[str, str] | None = None
        usage: LLMTokenUsageDTO | None = None
        async for chunk in events:
            if chunk.get("error"):
                # Its text can echo the prompt: not kept.
                raise ClientProviderError(
                    message=f"Provider '{self.provider}' ended the stream with an error."
                )
            usage = _chunk_usage(chunk) or usage
            choice = next(iter(chunk.get("choices") or []), None)
            if choice is None:
                continue
            content = (choice.get("delta") or {}).get("content") or ""
            if choice.get("finish_reason") is not None:
                final = (content, choice["finish_reason"])
            elif content:
                yield LLMStreamChunkDTO(content=content)
        if final is not None:
            yield LLMStreamChunkDTO(
                content=final[0], is_final=True, finish_reason=final[1], usage=usage
            )

    def _listed(self, payload: Any) -> tuple[Iterable[ListedModel], dict[str, Any] | None]:
        return [
            listed_model(item["id"], item.get("created"))
            for item in payload.get("data", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ], None

    # -- errors --------------------------------------------------------------------

    def _over_cap(self, response: httpx.Response) -> bool:
        if response.status_code == 413:
            return True
        if not self._options.token_cap_in_error:
            return False
        requested, limit = _token_numbers(response.text)
        return requested is not None and limit is not None and requested > limit

    def _retry_status(self, response: httpx.Response) -> bool:
        return super()._retry_status(response) and not self._over_cap(response)

    def _retry_at_once(self, response: httpx.Response) -> bool:
        return response.status_code == 400 and any(
            code in response.text for code in self._options.retry_error_codes
        )

    def _classify(
        self, response: httpx.Response, detail: ProviderErrorDetail
    ) -> ClientError | None:
        # 401/403 first: a key problem whatever the text says.
        if response.status_code in (401, 403) or not self._over_cap(response):
            return None
        requested, limit = (
            _token_numbers(response.text) if self._options.token_cap_in_error else (None, None)
        )
        return ClientRequestTooLargeError(
            message=detail.summary(), requested=requested, limit=limit
        )
