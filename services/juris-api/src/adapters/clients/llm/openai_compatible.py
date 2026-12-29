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
from typing import Annotated, Any, ClassVar, Literal

import httpx
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationInfo, model_validator

from adapters.clients.llm.base import listed_model
from adapters.clients.llm.http_client import BaseLLMClient, int_or_none, response_schema
from adapters.clients.llm.registry import AdapterContext, register_adapter
from core.dto.clients.llm import (
    LLMMessageDTO,
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.enums import MessageRoleEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientConfigurationError,
    ClientError,
    ClientInvalidResponseError,
    ClientProviderError,
    ClientRequestTooLargeError,
    ProviderErrorDetail,
)
from core.llm_models import ListedModel

# "... (TPM): Limit 8000, Requested 8882, ...": matched separately, the
# order isn't something to depend on.
_REQUESTED = re.compile(r"Requested\s+(\d+)")
_LIMIT = re.compile(r"Limit\s+(\d+)")

# Long enough not to match an ordinary error by accident.
_ErrorText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10)]


class OpenAICompatibleOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # The output cap's parameter.
    max_tokens_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    # Whether a stream's usage must be asked for (stream_options.include_usage).
    stream_include_usage: bool = True
    # Codes in a 400's body that mean the model's output didn't parse: a
    # sampling failure, tried again at once.
    retry_error_codes: tuple[str, ...] = ()
    # For an API that answers a bad key with a 400, not a 401: a 400 whose
    # error message contains one of these (any case) is a refused key.
    auth_error_texts: tuple[_ErrorText, ...] = ()
    # The error text gives the token cap ("Limit N, Requested M"): a 429 with
    # M over N is a request too large, never worth a retry.
    token_cap_in_error: bool = False
    # The API's path, added to a base URL that doesn't end with it (an env
    # var that holds the host alone).
    api_path: str = ""
    # Send a structured request's narrower response_schema (for agents, tool
    # names limited to the agent's own) instead of the response model's.
    send_response_schema: bool = False
    # What the API puts before the ids it reports ("models/" + id), in its
    # model list and its answers: taken off, so an id is the spec's everywhere.
    model_id_prefix: str = ""
    # For an API that reads only one system message: the system messages, which
    # all come first, are sent as one, in order and otherwise unchanged. A later
    # one is refused, never moved: its place says what it refers to.
    merge_system_messages: bool = False

    @model_validator(mode="after")
    def _fits_the_provider(self, info: ValidationInfo) -> OpenAICompatibleOptions:
        modes = (info.context or {}).get("structured_outputs", ())
        if self.merge_system_messages and "json_object" in modes:
            # That mode adds a system message at the end: every call would be refused.
            raise ValueError(
                "merge_system_messages can't be used with structured_output json_object"
            )
        return self


def _merged_system(messages: Iterable[LLMMessageDTO]) -> list[LLMMessageDTO]:
    """The leading system messages as one, separated by a blank line, then the rest."""

    rest = list(messages)
    system: list[str] = []
    while rest and rest[0].role is MessageRoleEnum.SYSTEM:
        system.append(rest.pop(0).content)
    if any(message.role is MessageRoleEnum.SYSTEM for message in rest):
        raise ClientConfigurationError(
            message="A system message after a user or assistant message can't be sent to "
            "a provider with merge_system_messages."
        )
    if not system:
        return rest
    return [LLMMessageDTO(role=MessageRoleEnum.SYSTEM, content="\n\n".join(system)), *rest]


def _token_numbers(text: str) -> tuple[int | None, int | None]:
    requested, limit = _REQUESTED.search(text), _LIMIT.search(text)
    return (
        int(requested.group(1)) if requested else None,
        int(limit.group(1)) if limit else None,
    )


def _error_message(response: httpx.Response) -> str:
    """
    The provider's own error message (``error.message``), "" without one.
    Never the rest of the body, which can echo the prompt. Some APIs wrap the
    error object in a list.
    """

    try:
        body = response.json()
    except ValueError:
        return ""
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message if isinstance(message, str) else ""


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
        self._sends_response_schema = self._options.send_response_schema

    def _body(self, request: LLMRequestDTO, *, stream: bool) -> dict[str, Any]:
        inference = request.inference
        messages: Iterable[LLMMessageDTO] = request.messages
        if self._options.merge_system_messages:
            messages = _merged_system(messages)
        model = inference.model or self._model
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": message.role.value, "content": message.content} for message in messages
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
            mode = self._context.model_structured_outputs.get(
                model, self._context.spec.structured_output
            )
            if mode == "json_object" and schema is not None:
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
        # Left out by some APIs when the model wrote no answer.
        content = (choice.get("message") or {}).get("content")
        return LLMResponseDTO(
            content=content if isinstance(content, str) else "",
            provider=self.provider,
            model=self._plain_id(payload.get("model") or requested_model),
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
        async for event in events:
            # Some APIs wrap an error event in a list.
            chunk = event[0] if isinstance(event, list) and event else event
            if not isinstance(chunk, dict):
                raise ClientInvalidResponseError(
                    message=f"Provider '{self.provider}' sent a stream event of an unknown shape."
                )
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

    def _plain_id(self, model_id: str) -> str:
        return model_id.removeprefix(self._options.model_id_prefix)

    def _listed(self, payload: Any) -> tuple[Iterable[ListedModel], dict[str, Any] | None]:
        return [
            listed_model(self._plain_id(item["id"]), item.get("created"))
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
        if response.status_code == 400 and self._options.auth_error_texts:
            message = _error_message(response).lower()
            if any(text.lower() in message for text in self._options.auth_error_texts):
                return ClientAuthenticationError()
        # 401/403 first: a key problem whatever the text says.
        if response.status_code in (401, 403) or not self._over_cap(response):
            return None
        requested, limit = (
            _token_numbers(response.text) if self._options.token_cap_in_error else (None, None)
        )
        return ClientRequestTooLargeError(
            message=detail.summary(), requested=requested, limit=limit
        )
