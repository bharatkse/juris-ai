"""
Anthropic (Claude) LLM client: the Messages API (POST /v1/messages) at
ANTHROPIC_BASE_URL, over plain httpx.

Why not the official ``anthropic`` SDK: since 1.0 it is built on
``httpx2``, a fork with its own classes, so it can't share our httpx
transport timeouts (LLMHTTPTimeouts), and the cancellation test that proves
a cancelled call closes its connection (test_call_cancellation.py) would
not see its traffic. Its retries would also have to be turned off: they
sleep through any retry-after whether or not the turn has the time
(adapters/clients/llm/retry.py). The wire format here follows
platform.claude.com/docs/en/api/messages/create (read 2026-12-25).

- The API key is read from the CredentialStore on every call
  (ANTHROPIC_API_KEY: the provider's key is server-side only, never stored
  from the UI) and sent as that request's ``Authorization: Bearer``. The
  client and its httpx.AsyncClient hold no key. API version 2026-10-21:
  no temperature/top_p (removed from the API; the 5.x models reject them
  anyway).
- Retries: 429 (honouring retry-after), 529 overloaded and other 5xx,
  unless ``x-should-retry: false``; connection failures and a connect
  timeout (no request reached Anthropic); all within the turn's deadline.
  400/401/403/404/413 are not retried. A streamed call is retried only
  before its first event.
- Errors map onto the core ClientError hierarchy like the other hosted
  clients, each with only a sanitized ProviderErrorDetail (status, error
  type, ``request-id``). No body is logged, kept or chained: it can echo
  the request or part of the key.
- Thinking: every catalog model thinks adaptively by default, and the
  ``thinking`` parameter is never sent (Sonnet/Opus 5.6 and Fable 5.2
  reject "disabled"). Thinking blocks come back empty (display "omitted",
  the default) and are skipped; the answer is the ``text`` blocks. Thinking
  counts toward max_tokens (config/model_budget.py sizes the cap for both)
  and is reported as reasoning_tokens (usage.output_tokens_details).
- Effort: a role's reasoning_effort is sent as ``output_config.effort``
  (only when the catalog says the model takes that value: the role-bound
  client drops it otherwise).
- Structured output: ``output_config.format`` json_schema (native
  structured outputs, grammar-constrained), not forced tool use: the 5.x
  models refuse a forced tool_choice, and a schema-valid answer is exactly
  what generate_structured() validates. The schema is adapted
  (anthropic_schema()): objects get additionalProperties false, and a
  free-form object (a dict with no listed keys, which the API could only
  fill with {}) is asked for as a JSON-encoded string and decoded back
  before the answer is returned, so callers see their own schema's shape.
- stop_reason "max_tokens" on a structured call raises
  ClientOutputTruncatedError (the JSON is cut off, or thinking used the
  whole cap); "refusal" raises ClientProviderError.
- SYSTEM messages go into the top-level ``system`` (only text we wrote is
  SYSTEM; agents/CLAUDE.md), in order. With prompt caching on
  (ANTHROPIC_PROMPT_CACHING) the last system block carries cache_control,
  so the stable prefix is read from cache on the next call.

Metrics, token usage (cache read/write tokens too) and the per-request
token quota come from LLMClient.generate(), as for every provider.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Any

import httpx
from pydantic import SecretStr

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from adapters.clients.llm.retry import retry_wait
from adapters.observability.logger import get_logger
from core.credentials import CredentialStore, read_api_key
from core.dto.clients.llm import (
    LLMMessageDTO,
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.enums import LLMProviderEnum, MessageRoleEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
    ProviderErrorDetail,
)
from core.llm_models import ListedModel

log = get_logger(__name__)

API_VERSION = "2026-10-21"
_MESSAGES_PATH = "/v1/messages"
_MODELS_PATH = "/v1/models"
# The Models API's page size limit.
_MODELS_PAGE_LIMIT = 1000
# Sent when a request names no cap: the API requires max_tokens.
_DEFAULT_MAX_TOKENS = 4096
_OVERLOADED = 529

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


class _AnthropicStatusError(httpx.HTTPStatusError):
    """A non-2xx answer; carries the response for retry-after."""


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, _AnthropicStatusError):
        response = exc.response
        if response.headers.get("x-should-retry", "").lower() == "false":
            return False
        status = response.status_code
        return status in (408, 409, 429) or status >= 500
    if isinstance(exc, httpx.TimeoutException):
        # A read timeout may have been processed; only a connect timeout
        # is safe to repeat.
        return isinstance(exc, httpx.ConnectTimeout)
    return isinstance(exc, httpx.TransportError)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _usage(usage: Any) -> LLMTokenUsageDTO | None:
    """
    Anthropic's usage as ours. prompt_tokens is the whole input:
    input_tokens plus the cache read and write tokens (the API counts them
    apart). reasoning_tokens is output_tokens_details.thinking_tokens,
    part of output_tokens.
    """

    if not isinstance(usage, dict):
        return None
    input_tokens = _int(usage.get("input_tokens"))
    output_tokens = _int(usage.get("output_tokens"))
    if input_tokens is None or output_tokens is None:
        return None
    cache_read = _int(usage.get("cache_read_input_tokens"))
    cache_write = _int(usage.get("cache_creation_input_tokens"))
    details = usage.get("output_tokens_details")
    thinking = _int(details.get("thinking_tokens")) if isinstance(details, dict) else None
    prompt = input_tokens + (cache_read or 0) + (cache_write or 0)
    return LLMTokenUsageDTO(
        prompt_tokens=prompt,
        completion_tokens=output_tokens,
        total_tokens=prompt + output_tokens,
        reasoning_tokens=thinking,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
    )


def _failure(exc: Exception, *, model: str) -> tuple[ClientError, ProviderErrorDetail]:
    """The client error for a failed call, with only a sanitized detail."""

    response = exc.response if isinstance(exc, _AnthropicStatusError) else None
    detail = ProviderErrorDetail(
        provider=LLMProviderEnum.ANTHROPIC.value,
        model=model,
        error_type=type(exc).__name__.lstrip("_"),
        status_code=response.status_code if response is not None else None,
        request_id=response.headers.get("request-id") if response is not None else None,
    )
    error: ClientError
    if response is not None:
        status = response.status_code
        if status == 401:
            error = ClientAuthenticationError()
        elif status == 403:
            error = ClientAuthorizationError()
        elif status == 429:
            error = ClientRateLimitError()
        elif status == 413:
            error = ClientRequestTooLargeError(message=detail.summary())
        elif status >= 500:
            # 529 overloaded included: the provider's side, worth a failover.
            error = ClientServiceUnavailableError(message=detail.summary())
        else:
            # 400 (a bad request: never retried), 404 (unknown model), ...
            error = ClientProviderError(message=detail.summary())
    elif isinstance(exc, httpx.TimeoutException):
        error = ClientTimeoutError()
    elif isinstance(exc, httpx.TransportError):
        error = ClientConnectionError()
    else:
        error = ClientProviderError(message=detail.summary())
    return error.with_detail(detail), detail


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


class AnthropicClient(LLMClient):
    def __init__(
        self,
        *,
        credentials: CredentialStore,
        model: str,
        base_url: str,
        timeouts: LLMHTTPTimeouts | None = None,
        prompt_caching: bool | Callable[[], bool] = False,
    ) -> None:
        self._credentials = credentials
        self._model = model
        self._prompt_caching = prompt_caching
        self._timeouts = timeouts if timeouts is not None else LLMHTTPTimeouts()
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=self._timeouts.for_call(stream=False),
        )

    def __repr__(self) -> str:
        return f"AnthropicClient(model={self._model!r})"

    @property
    def provider(self) -> str:
        return LLMProviderEnum.ANTHROPIC.value

    @property
    def model(self) -> str:
        return self._model

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- calls ---------------------------------------------------------------

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        body = self._body(request, stream=False)
        # Before the error mapping below: a missing key surfaces as itself.
        api_key = await self._api_key()

        try:
            response = await self._send(api_key, body, stream=False)
        except Exception as exc:
            raise self._failed(exc, model=body["model"], operation="anthropic_generate") from None

        try:
            payload = response.json()
            blocks = payload["content"]
            if not isinstance(blocks, list):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise ClientInvalidResponseError(message="Anthropic returned no content.") from None

        stop_reason = payload.get("stop_reason")
        model = payload.get("model") or body["model"]
        usage = _usage(payload.get("usage"))
        content = "".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )

        if stop_reason == "refusal":
            log.warning(
                "Provider declined the request.",
                extra={
                    "operation": "anthropic_refusal",
                    "provider": self.provider,
                    "model": model,
                    "category": (payload.get("stop_details") or {}).get("category"),
                },
            )
            raise ClientProviderError(message=f"Provider '{self.provider}' declined the request.")

        if stop_reason == "max_tokens" and request.response_format is not None:
            log.warning(
                "Structured response cut off at the output cap.",
                extra={
                    "operation": "llm_output_truncated",
                    "provider": self.provider,
                    "model": model,
                    "finish_reason": stop_reason,
                    "max_tokens": body["max_tokens"],
                    "completion_tokens": usage.completion_tokens if usage else None,
                    "reasoning_tokens": usage.reasoning_tokens if usage else None,
                    "content_chars": len(content),
                },
            )
            raise ClientOutputTruncatedError()

        if not content.strip():
            log.error(
                "Provider '%s' returned an empty completion.",
                self.provider,
                extra={"model": model, "finish_reason": stop_reason},
            )
            raise ClientInvalidResponseError(
                message=f"Provider '{self.provider}' returned an empty completion."
            )

        if request.response_format is not None:
            content = self._decoded(content, request)

        return LLMResponseDTO(
            content=content,
            provider=self.provider,
            model=model,
            finish_reason=stop_reason,
            usage=usage,
            metadata={"id": payload.get("id")},
        )

    async def _stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Stream a message (server-sent events). Text deltas are yielded;
        thinking deltas are skipped. Usage arrives in message_start (input)
        and message_delta (output, cumulative), so the final chunk carries
        it with the stop_reason.
        """

        body = self._body(request, stream=True)
        api_key = await self._api_key()

        try:
            response = await self._send(api_key, body, stream=True)
        except Exception as exc:
            raise self._failed(exc, model=body["model"], operation="anthropic_stream") from None

        usage_fields: dict[str, Any] = {}
        stop_reason: str | None = None
        try:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[len("data:") :].strip())
                except ValueError:
                    raise ClientInvalidResponseError(
                        message="Anthropic sent a stream event that isn't JSON."
                    ) from None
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
                content="",
                is_final=True,
                finish_reason=stop_reason,
                usage=_usage(usage_fields),
            )
        except httpx.HTTPError as exc:
            raise self._failed(exc, model=body["model"], operation="anthropic_stream") from None
        finally:
            await response.aclose()

    async def list_models(self) -> list[ListedModel]:
        """
        The models the key can use, with each one's release date:
        GET /v1/models (no tokens used). Raises the same sanitized
        ClientError as a call, or LLMCredentialMissingError. Not retried;
        the caller bounds the time.
        """

        api_key = await self._api_key()
        listed: list[ListedModel] = []
        after: str | None = None
        try:
            while True:
                params: dict[str, Any] = {"limit": _MODELS_PAGE_LIMIT}
                if after is not None:
                    params["after_id"] = after
                request = self._http.build_request(
                    "GET", _MODELS_PATH, params=params, headers=self._headers(api_key)
                )
                response = await self._http.send(request)
                if not response.is_success:
                    await response.aclose()
                    raise _AnthropicStatusError(
                        f"Anthropic returned {response.status_code}",
                        request=request,
                        response=response,
                    )
                page = response.json()
                listed.extend(
                    _listed(item)
                    for item in page.get("data", [])
                    if isinstance(item, dict) and isinstance(item.get("id"), str)
                )
                after = page.get("last_id")
                if not page.get("has_more") or not isinstance(after, str):
                    return listed
        except Exception as exc:
            raise self._failed(exc, model=self._model, operation="anthropic_list_models") from None

    # -- internals -----------------------------------------------------------

    async def _api_key(self) -> SecretStr:
        return await read_api_key(self._credentials, LLMProviderEnum.ANTHROPIC)

    @staticmethod
    def _headers(api_key: SecretStr) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key.get_secret_value()}",
            "anthropic-version": API_VERSION,
        }

    def _failed(self, exc: Exception, *, model: str, operation: str) -> ClientError:
        error, detail = _failure(exc, model=model)
        log.warning(
            "LLM provider call failed.", extra={"operation": operation, **detail.log_fields()}
        )
        return error

    async def _send(
        self, api_key: SecretStr, body: dict[str, Any], *, stream: bool
    ) -> httpx.Response:
        """
        POST the message, retrying within the deadline. A streamed response
        is returned open; the caller closes it.
        """

        attempt = 0
        while True:
            request = self._http.build_request(
                "POST",
                _MESSAGES_PATH,
                json=body,
                headers=self._headers(api_key),
                timeout=self._timeouts.for_call(stream=stream),
            )
            try:
                response = await self._http.send(request, stream=stream)
                if response.is_success:
                    return response
                await response.aread()
                await response.aclose()
                raise _AnthropicStatusError(
                    f"Anthropic returned {response.status_code}",
                    request=request,
                    response=response,
                )
            except (_AnthropicStatusError, httpx.TransportError) as exc:
                if not _retryable(exc):
                    raise
                wait = retry_wait(provider=self.provider, exc=exc, attempt=attempt)
                if wait is None:
                    raise
            attempt += 1
            await asyncio.sleep(wait)

    def _caching(self) -> bool:
        caching = self._prompt_caching
        return caching() if callable(caching) else caching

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
            if self._caching():
                blocks[-1]["cache_control"] = {"type": "ephemeral"}
            body["system"] = blocks
        if stream:
            body["stream"] = True
        output_config: dict[str, Any] = {}
        if inference.reasoning_effort is not None:
            output_config["effort"] = inference.reasoning_effort
        schema = self._response_schema(request)
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": anthropic_schema(schema)}
        if output_config:
            body["output_config"] = output_config
        return body

    @staticmethod
    def _response_schema(request: LLMRequestDTO) -> dict[str, Any] | None:
        """The JSON Schema generate_structured() put in response_format."""

        response_format = request.response_format
        if not isinstance(response_format, dict):
            return None
        json_schema = response_format.get("json_schema")
        if isinstance(json_schema, dict) and isinstance(json_schema.get("schema"), dict):
            schema: dict[str, Any] = json_schema["schema"]
            return schema
        return None

    def _decoded(self, content: str, request: LLMRequestDTO) -> str:
        """The answer with encoded free-form objects decoded (see anthropic_schema)."""

        schema = self._response_schema(request)
        if schema is None:
            return content
        try:
            parsed = json.loads(content)
        except ValueError:
            # Not JSON: left for generate_structured()'s validation to reject.
            return content
        return json.dumps(decode_structured(parsed, schema))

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
