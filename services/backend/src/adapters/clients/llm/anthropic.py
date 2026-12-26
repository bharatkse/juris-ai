"""
The adapter for Anthropic's Messages API (POST /v1/messages), over httpx.

Why not the official ``anthropic`` SDK: since 1.0 it is built on
``httpx2``, a fork with its own classes, so it can't share our httpx
transport timeouts (LLMHTTPTimeouts), and the cancellation test that proves
a cancelled call closes its connection (test_call_cancellation.py) would
not see its traffic. Its retries would also have to be turned off: they
sleep through any retry-after whether or not the turn has the time
(adapters/clients/llm/retry.py). The wire format here follows
platform.claude.com/docs/en/api/messages/create (read 2026-12-25).

What differs from BaseLLMClient's defaults:

- API version 2026-10-21: no temperature/top_p (removed from the API; the
  5.x models reject them anyway).
- Retries: also 408 and 409; none when ``x-should-retry: false``. 529 is
  overloaded.
- Thinking: every catalog model thinks adaptively by default, and the
  ``thinking`` parameter is never sent (some reject "disabled"). Thinking
  blocks come back empty (display "omitted", the default) and are skipped;
  the answer is the ``text`` blocks. Thinking counts toward max_tokens and
  is reported as reasoning_tokens (usage.output_tokens_details).
- Structured output: ``output_config.format`` json_schema (native
  structured outputs, grammar-constrained), not forced tool use: the 5.x
  models refuse a forced tool_choice, and a schema-valid answer is exactly
  what generate_structured() validates. The schema is adapted
  (anthropic_schema()): objects get additionalProperties false, and a
  free-form object (a dict with no listed keys, which the API could only
  fill with {}) is asked for as a JSON-encoded string and decoded back
  before the answer is returned, so callers see their own schema's shape.
- stop_reason "max_tokens" on a structured call is always a truncation (the
  JSON is cut off, or thinking used the whole cap); "refusal" raises
  ClientProviderError.
- SYSTEM messages go into the top-level ``system`` (only text we wrote is
  SYSTEM; agents/CLAUDE.md), in order. With the prompt_caching option the
  last system block carries cache_control, so the stable prefix is read from
  cache on the next call.
"""

from __future__ import annotations

import copy
import json
from collections.abc import AsyncIterator, Iterable
from datetime import datetime
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr

from adapters.clients.llm.http_client import BaseLLMClient, int_or_none, response_schema
from adapters.clients.llm.registry import AdapterContext, register_adapter
from adapters.observability.logger import get_logger
from core.dto.clients.llm import (
    LLMMessageDTO,
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.enums import MessageRoleEnum
from core.exceptions.client import ClientProviderError, ClientServiceUnavailableError
from core.llm_models import ListedModel

log = get_logger(__name__)

API_VERSION = "2026-10-21"
# The Models API's page size limit.
_MODELS_PAGE_LIMIT = 1000
# Sent when a request names no cap: the API requires max_tokens.
_DEFAULT_MAX_TOKENS = 4096

# JSON Schema keywords the structured-output grammar rejects (schema
# rules, read 2026-12-25); moved into the description, as the SDK helpers do.
_UNSUPPORTED_KEYWORDS = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
)
_ENCODED_OBJECT_NOTE = "A JSON object, encoded as a string."


def _usage(usage: Any) -> LLMTokenUsageDTO | None:
    """
    Anthropic's usage as ours. prompt_tokens is the whole input:
    input_tokens plus the cache read and write tokens (the API counts them
    apart). reasoning_tokens is output_tokens_details.thinking_tokens,
    part of output_tokens.
    """

    if not isinstance(usage, dict):
        return None
    input_tokens = int_or_none(usage.get("input_tokens"))
    output_tokens = int_or_none(usage.get("output_tokens"))
    if input_tokens is None or output_tokens is None:
        return None
    cache_read = int_or_none(usage.get("cache_read_input_tokens"))
    cache_write = int_or_none(usage.get("cache_creation_input_tokens"))
    details = usage.get("output_tokens_details")
    thinking = int_or_none(details.get("thinking_tokens")) if isinstance(details, dict) else None
    prompt = input_tokens + (cache_read or 0) + (cache_write or 0)
    return LLMTokenUsageDTO(
        prompt_tokens=prompt,
        completion_tokens=output_tokens,
        total_tokens=prompt + output_tokens,
        reasoning_tokens=thinking,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
    )


# -- structured output schemas -------------------------------------------------


def _is_free_object(node: dict[str, Any]) -> bool:
    """An object with no listed keys that may hold any (a dict / map)."""

    return (
        node.get("type") == "object"
        and not node.get("properties")
        and node.get("additionalProperties", True) is not False
    )


def anthropic_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """
    ``schema`` adapted to the structured-output rules: every object closed
    (additionalProperties false), a free-form object asked for as a
    JSON-encoded string (decode_structured() turns it back), oneOf as
    anyOf, and numeric/array constraints moved into the description.
    """

    def adapt(node: Any) -> Any:
        if isinstance(node, list):
            return [adapt(item) for item in node]
        if not isinstance(node, dict):
            return node
        if _is_free_object(node):
            description = " ".join(
                part for part in (node.get("description"), _ENCODED_OBJECT_NOTE) if part
            )
            encoded: dict[str, Any] = {"type": "string", "description": description}
            if "title" in node:
                encoded["title"] = node["title"]
            return encoded
        out: dict[str, Any] = {}
        notes: list[str] = []
        for key, value in node.items():
            if key in _UNSUPPORTED_KEYWORDS:
                notes.append(f"{key}: {value}")
            elif key == "minItems" and isinstance(value, int) and value > 1:
                notes.append(f"minItems: {value}")
            elif key == "oneOf":
                out["anyOf"] = adapt(value)
            elif key in ("properties", "$defs", "definitions"):
                out[key] = {name: adapt(sub) for name, sub in value.items()}
            else:
                out[key] = adapt(value)
        if notes:
            out["description"] = " ".join(
                part for part in (out.get("description"), f"({'; '.join(notes)})") if part
            )
        if out.get("type") == "object" or "properties" in out:
            out["additionalProperties"] = False
        return out

    adapted = adapt(copy.deepcopy(schema))
    return adapted if isinstance(adapted, dict) else schema


def decode_structured(value: Any, schema: dict[str, Any]) -> Any:
    """
    ``value`` (the model's JSON, parsed) with every field the original
    ``schema`` declares as a free-form object decoded from the string
    anthropic_schema() asked for. Anything else is left as it is, so a
    wrong answer still fails validation where it should.
    """

    defs = {**schema.get("definitions", {}), **schema.get("$defs", {})}

    def resolve(node: dict[str, Any]) -> dict[str, Any]:
        seen = 0
        while isinstance(node, dict) and "$ref" in node and seen < 32:
            name = str(node["$ref"]).rsplit("/", 1)[-1]
            node = defs.get(name, {})
            seen += 1
        return node

    def walk(item: Any, node: Any) -> Any:
        if not isinstance(node, dict):
            return item
        node = resolve(node)
        if _is_free_object(node):
            if isinstance(item, str):
                try:
                    decoded = json.loads(item)
                except ValueError:
                    return item
                return decoded if isinstance(decoded, dict) else item
            return item
        for branch_key in ("anyOf", "oneOf", "allOf"):
            for branch in node.get(branch_key, ()):
                item = walk(item, branch)
        if isinstance(item, dict) and isinstance(node.get("properties"), dict):
            return {
                key: walk(sub, node["properties"].get(key)) if key in node["properties"] else sub
                for key, sub in item.items()
            }
        if isinstance(item, list) and isinstance(node.get("items"), dict):
            return [walk(sub, node["items"]) for sub in item]
        return item

    return walk(value, schema)


def _listed(item: dict[str, Any]) -> ListedModel:
    created = item.get("created_at")
    at: datetime | None = None
    if isinstance(created, str):
        try:
            at = datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            at = None
    return ListedModel(model=item["id"], created_at=at)


class AnthropicOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt_caching: bool = False


@register_adapter("anthropic")
class AnthropicClient(BaseLLMClient):
    options_model: ClassVar[type[BaseModel]] = AnthropicOptions
    completions_path = "/v1/messages"
    models_path = "/v1/models"
    request_id_header = "request-id"
    cap_always_truncates = True

    def __init__(self, context: AdapterContext) -> None:
        super().__init__(context)
        self._options = AnthropicOptions.model_validate(dict(context.options))

    def _headers(self, api_key: SecretStr | None) -> dict[str, str]:
        return {**super()._headers(api_key), "anthropic-version": API_VERSION}

    # -- the request -----------------------------------------------------------

    def _body(self, request: LLMRequestDTO, *, stream: bool) -> dict[str, Any]:
        inference = request.inference
        system, messages = self._split(request.messages)
        body: dict[str, Any] = {
            "model": inference.model or self._model,
            "max_tokens": inference.max_output_tokens or _DEFAULT_MAX_TOKENS,
            "messages": messages,
        }
        if system:
            blocks: list[dict[str, Any]] = [{"type": "text", "text": text} for text in system]
            if self._options.prompt_caching:
                blocks[-1]["cache_control"] = {"type": "ephemeral"}
            body["system"] = blocks
        if stream:
            body["stream"] = True
        schema = response_schema(request)
        if schema is not None:
            body["output_config"] = {
                "format": {"type": "json_schema", "schema": anthropic_schema(schema)}
            }
        return body

    @staticmethod
    def _split(
        messages: tuple[LLMMessageDTO, ...],
    ) -> tuple[list[str], list[dict[str, str]]]:
        """
        SYSTEM messages (in order) for the top-level system, the rest as
        user/assistant turns. Consecutive same-role turns are kept apart;
        the API joins them.
        """

        system: list[str] = []
        turns: list[dict[str, str]] = []
        for message in messages:
            if message.role is MessageRoleEnum.SYSTEM:
                system.append(message.content)
            else:
                role = "assistant" if message.role is MessageRoleEnum.ASSISTANT else "user"
                turns.append({"role": role, "content": message.content})
        return system, turns

    # -- the answer --------------------------------------------------------------

    def _parse(self, payload: Any, *, requested_model: str) -> LLMResponseDTO:
        blocks = payload["content"]
        if not isinstance(blocks, list):
            raise TypeError
        stop_reason = payload.get("stop_reason")
        model = payload.get("model") or requested_model
        if stop_reason == "refusal":
            log.warning(
                "Provider declined the request.",
                extra={
                    "operation": f"{self.provider}_refusal",
                    "provider": self.provider,
                    "model": model,
                    "category": (payload.get("stop_details") or {}).get("category"),
                },
            )
            raise ClientProviderError(message=f"Provider '{self.provider}' declined the request.")
        return LLMResponseDTO(
            content="".join(
                block.get("text", "")
                for block in blocks
                if isinstance(block, dict) and block.get("type") == "text"
            ),
            provider=self.provider,
            model=model,
            finish_reason=stop_reason,
            usage=_usage(payload.get("usage")),
            metadata={"id": payload.get("id")},
        )

    def _answer_text(self, content: str, request: LLMRequestDTO) -> str:
        """The answer with encoded free-form objects decoded (see anthropic_schema)."""

        schema = response_schema(request)
        if schema is None:
            return content
        try:
            parsed = json.loads(content)
        except ValueError:
            # Not JSON: left for generate_structured()'s validation to reject.
            return content
        return json.dumps(decode_structured(parsed, schema))

    async def _parse_stream(self, events: AsyncIterator[Any]) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Text deltas are yielded; thinking deltas are skipped. Usage arrives
        in message_start (input) and message_delta (output, cumulative), so
        the final chunk carries it with the stop_reason.
        """

        usage_fields: dict[str, Any] = {}
        stop_reason: str | None = None
        async for event in events:
            kind = event.get("type")
            if kind == "message_start":
                usage_fields.update((event.get("message") or {}).get("usage") or {})
            elif kind == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield LLMStreamChunkDTO(content=delta["text"])
            elif kind == "message_delta":
                stop_reason = (event.get("delta") or {}).get("stop_reason") or stop_reason
                usage_fields.update(
                    {k: v for k, v in (event.get("usage") or {}).items() if v is not None}
                )
            elif kind == "error":
                raise ClientServiceUnavailableError(
                    message=f"Provider '{self.provider}' ended the stream with an error."
                )
            elif kind == "message_stop":
                break
        yield LLMStreamChunkDTO(
            content="", is_final=True, finish_reason=stop_reason, usage=_usage(usage_fields)
        )

    # -- the model list, retries ---------------------------------------------------

    def _models_query(self) -> dict[str, Any]:
        return {"limit": _MODELS_PAGE_LIMIT}

    def _listed(self, payload: Any) -> tuple[Iterable[ListedModel], dict[str, Any] | None]:
        page = [
            _listed(item)
            for item in payload.get("data", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        after = payload.get("last_id")
        if not payload.get("has_more") or not isinstance(after, str):
            return page, None
        return page, {**self._models_query(), "after_id": after}

    def _retry_status(self, response: httpx.Response) -> bool:
        if response.headers.get("x-should-retry", "").lower() == "false":
            return False
        return response.status_code in (408, 409) or super()._retry_status(response)
