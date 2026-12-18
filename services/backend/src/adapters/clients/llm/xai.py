"""
xAI (Grok) LLM client: the OpenAI-compatible chat completions API at
XAI_BASE_URL (https://api.x.ai/v1), over plain httpx (no SDK).

- The API key is read from the CredentialStore on every call (database
  over XAI_API_KEY) and sent as that request's Authorization header. The
  client and its httpx.AsyncClient hold no key.
- Retries: 429 (unless the request is over the token cap), 5xx and
  connection failures, a connect timeout included (no request reached
  xAI), within the turn's deadline (adapters/clients/llm/retry.py). A
  streamed call is retried only before its first chunk.
- Transport timeouts per request (LLMHTTPTimeouts: connect, read, stream
  idle), separate from the turn's deadline, which cancels the call (and
  so closes its connection) when the turn's time is up.
- Errors map onto the core ClientError hierarchy like GroqClient's, each
  carrying only a sanitized ProviderErrorDetail (status, error type,
  request id). No provider body is logged, kept or chained: it can echo
  the request (the user's documents) or part of the key.
- Reasoning models: the answer is ``message.content``; the reasoning
  trace xAI returns beside it (``reasoning_content``) is never read, and
  stream chunks carrying only reasoning are skipped. The output cap is
  sent as ``max_completion_tokens`` (``max_tokens`` is deprecated there);
  it counts reasoning tokens as well as the visible answer (measured
  2026-12-16), so config/model_budget.py reserves room for both.
- No tool calling: LLMRequestDTO carries no tools (agents decide through
  the decision schema, review A19).

Metrics, token usage and the per-request token quota come from
LLMClient.generate(), as for every provider.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import httpx
from pydantic import SecretStr

from adapters.clients.llm.base import LLMClient, listed_model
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
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientError,
    ClientInvalidResponseError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
    ProviderErrorDetail,
)
from core.llm_models import ListedModel

log = get_logger(__name__)

_COMPLETIONS_PATH = "/chat/completions"
_MODELS_PATH = "/models"
_STREAM_DONE = "[DONE]"


class _XAIStatusError(httpx.HTTPStatusError):
    """A non-2xx answer; carries the response for retry-after."""


def _too_large(response: httpx.Response) -> bool:
    return response.status_code == 413


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, _XAIStatusError):
        status = exc.response.status_code
        return (status == 429 and not _too_large(exc.response)) or status >= 500
    if isinstance(exc, httpx.TimeoutException):
        # A read timeout may have been processed; only a connect timeout
        # is safe to repeat.
        return isinstance(exc, httpx.ConnectTimeout)
    return isinstance(exc, httpx.TransportError)


def _usage(usage: Any) -> LLMTokenUsageDTO | None:
    """
    An OpenAI-style usage object as ours. reasoning_tokens from
    completion_tokens_details when xAI sends it (reasoning models).
    """

    if not isinstance(usage, dict):
        return None
    try:
        details = usage.get("completion_tokens_details")
        reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
        return LLMTokenUsageDTO(
            prompt_tokens=int(usage["prompt_tokens"]),
            completion_tokens=int(usage["completion_tokens"]),
            total_tokens=int(usage["total_tokens"]),
            reasoning_tokens=reasoning if isinstance(reasoning, int) else None,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _failure(exc: Exception, *, model: str) -> tuple[ClientError, ProviderErrorDetail]:
    """The client error for a failed call, with only a sanitized detail."""

    response = exc.response if isinstance(exc, _XAIStatusError) else None
    detail = ProviderErrorDetail(
        provider=LLMProviderEnum.XAI.value,
        model=model,
        error_type=type(exc).__name__.lstrip("_"),
        status_code=response.status_code if response is not None else None,
        request_id=response.headers.get("x-request-id") if response is not None else None,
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
            error = ClientServiceUnavailableError(message=detail.summary())
        else:
            error = ClientProviderError(message=detail.summary())
    elif isinstance(exc, httpx.TimeoutException):
        error = ClientTimeoutError()
    elif isinstance(exc, httpx.TransportError):
        error = ClientConnectionError()
    else:
        error = ClientProviderError(message=detail.summary())
    return error.with_detail(detail), detail


class XAIClient(LLMClient):
    def __init__(
        self,
        *,
        credentials: CredentialStore,
        model: str,
        base_url: str,
        timeouts: LLMHTTPTimeouts | None = None,
    ) -> None:
        self._credentials = credentials
        self._model = model
        # Transport timeouts, set on every request (_send); the client's own
        # are the non-streamed ones, for list_models().
        self._timeouts = timeouts if timeouts is not None else LLMHTTPTimeouts()
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=self._timeouts.for_call(stream=False),
        )

    def __repr__(self) -> str:
        return f"XAIClient(model={self._model!r})"

    @property
    def provider(self) -> str:
        return LLMProviderEnum.XAI.value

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
            raise self._failed(exc, model=body["model"], operation="xai_generate") from None

        try:
            payload = response.json()
            choice = payload["choices"][0]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ClientInvalidResponseError(
                message="xAI returned no completion choices."
            ) from None

        if not isinstance(content, str) or not content.strip():
            log.error(
                "Provider '%s' returned an empty completion.",
                self.provider,
                extra={"model": body["model"], "finish_reason": choice.get("finish_reason")},
            )
            raise ClientInvalidResponseError(
                message=f"Provider '{self.provider}' returned an empty completion."
            )

        return LLMResponseDTO(
            content=content,
            provider=self.provider,
            model=payload.get("model") or body["model"],
            finish_reason=choice.get("finish_reason"),
            usage=_usage(payload.get("usage")),
            metadata={"id": payload.get("id")},
        )

    async def _stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Stream a completion. Sent with stream_options.include_usage: xAI's
        usage comes in a last chunk with no choices, after the one with the
        finish_reason, so that final chunk is held until the stream ends
        and carries it.
        """

        body = self._body(request, stream=True)
        api_key = await self._api_key()

        try:
            response = await self._send(api_key, body, stream=True)
        except Exception as exc:
            raise self._failed(exc, model=body["model"], operation="xai_stream") from None

        final: LLMStreamChunkDTO | None = None
        usage: LLMTokenUsageDTO | None = None
        try:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == _STREAM_DONE:
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    raise ClientInvalidResponseError(
                        message="xAI sent a stream chunk that isn't JSON."
                    ) from None
                usage = _usage(chunk.get("usage")) or usage
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                finish_reason = choice.get("finish_reason")
                if finish_reason is not None:
                    final = LLMStreamChunkDTO(
                        content=delta.get("content") or "",
                        is_final=True,
                        finish_reason=finish_reason,
                    )
                    continue
                if not delta.get("content"):
                    # Reasoning (delta.reasoning_content) or a role-only chunk.
                    continue
                yield LLMStreamChunkDTO(content=delta["content"])
            if final is not None:
                yield replace(final, usage=usage)
        except httpx.HTTPError as exc:
            raise self._failed(exc, model=body["model"], operation="xai_stream") from None
        finally:
            await response.aclose()

    async def list_models(self) -> list[ListedModel]:
        """
        The models the current key can use, with each one's "created" date:
        GET /models (no tokens used).
        Raises the same sanitized ClientError as a call, or
        LLMCredentialMissingError. Not retried; the caller bounds the time.
        """

        api_key = await self._api_key()
        request = self._http.build_request(
            "GET",
            _MODELS_PATH,
            headers={"Authorization": f"Bearer {api_key.get_secret_value()}"},
        )
        try:
            response = await self._http.send(request)
            if not response.is_success:
                await response.aclose()
                raise _XAIStatusError(
                    f"xAI returned {response.status_code}", request=request, response=response
                )
            body = response.json()
            return [
                listed_model(item["id"], item.get("created"))
                for item in body.get("data", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            ]
        except Exception as exc:
            raise self._failed(exc, model=self._model, operation="xai_list_models") from None

    # -- internals -----------------------------------------------------------

    async def _api_key(self) -> SecretStr:
        """
        This call's key, read before the error mapping so a missing key
        surfaces as itself; notes whose it is for the call's usage record.
        """

        return await read_api_key(self._credentials, LLMProviderEnum.XAI)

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
        POST the completion, retrying within the deadline. A streamed
        response is returned open; the caller closes it.
        """

        attempt = 0
        while True:
            request = self._http.build_request(
                "POST",
                _COMPLETIONS_PATH,
                json=body,
                headers={"Authorization": f"Bearer {api_key.get_secret_value()}"},
                timeout=self._timeouts.for_call(stream=stream),
            )
            try:
                response = await self._http.send(request, stream=stream)
                if response.is_success:
                    return response
                await response.aread()
                await response.aclose()
                raise _XAIStatusError(
                    f"xAI returned {response.status_code}", request=request, response=response
                )
            except (_XAIStatusError, httpx.TransportError) as exc:
                if not _retryable(exc):
                    raise
                wait = retry_wait(provider=self.provider, exc=exc, attempt=attempt)
                if wait is None:
                    raise
            attempt += 1
            await asyncio.sleep(wait)

    def _body(self, request: LLMRequestDTO, *, stream: bool) -> dict[str, Any]:
        inference = request.inference
        body: dict[str, Any] = {
            "model": inference.model or self._model,
            "messages": self._to_messages(request.messages),
            "temperature": inference.temperature,
        }
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        if inference.top_p is not None:
            body["top_p"] = inference.top_p
        if inference.reasoning_effort is not None:
            body["reasoning_effort"] = inference.reasoning_effort
        if inference.max_output_tokens is not None:
            body["max_completion_tokens"] = inference.max_output_tokens
        if request.response_format is not None:
            body["response_format"] = request.response_format
        return body

    @staticmethod
    def _to_messages(messages: tuple[LLMMessageDTO, ...]) -> list[dict[str, str]]:
        return [{"role": message.role.value, "content": message.content} for message in messages]
