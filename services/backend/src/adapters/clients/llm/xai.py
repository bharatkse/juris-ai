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
- Errors map onto the core ClientError hierarchy like GroqClient's. A
  401/403 body is never kept (a provider may echo part of the key).
- No tool calling: LLMRequestDTO carries no tools (agents decide through
  the decision schema, review A19).

Metrics, token usage and the per-request token quota come from
LLMClient.generate(), as for every provider.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
from pydantic import SecretStr

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.retry import retry_wait
from adapters.observability.logger import get_logger
from core.credentials import CredentialStore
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
)

log = get_logger(__name__)

_COMPLETIONS_PATH = "/chat/completions"
_CONNECT_TIMEOUT_SECONDS = 5.0
# Most characters of a provider error body kept in an exception message
# (logged server-side; ClientError messages are never shown to clients).
_ERROR_TEXT_CHARS = 300
_STREAM_DONE = "[DONE]"


class _XAIStatusError(httpx.HTTPStatusError):
    """A non-2xx answer; carries the response for retry-after."""


def _error_text(response: httpx.Response) -> str:
    """xAI's error message, shortened. Never called for 401/403."""

    try:
        body = response.json()
    except ValueError:
        return response.text[:_ERROR_TEXT_CHARS]
    if isinstance(body, dict):
        text = body.get("error") or body.get("message") or body.get("code") or ""
        if isinstance(text, dict):
            text = text.get("message") or ""
        return str(text)[:_ERROR_TEXT_CHARS]
    return str(body)[:_ERROR_TEXT_CHARS]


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


def _map_error(exc: Exception) -> ClientError:
    if isinstance(exc, _XAIStatusError):
        response = exc.response
        status = response.status_code
        if status == 401:
            return ClientAuthenticationError()
        if status == 403:
            return ClientAuthorizationError()
        if status == 429:
            return ClientRateLimitError()
        if status == 413:
            return ClientRequestTooLargeError(message=_error_text(response) or None)
        if status >= 500:
            return ClientServiceUnavailableError(
                message=f"xAI returned {status}: {_error_text(response)}"
            )
        return ClientProviderError(message=f"xAI returned {status}: {_error_text(response)}")
    if isinstance(exc, httpx.TimeoutException):
        return ClientTimeoutError()
    if isinstance(exc, httpx.TransportError):
        return ClientConnectionError()
    return ClientProviderError(message=f"xAI call failed: {type(exc).__name__}")


class XAIClient(LLMClient):
    def __init__(
        self,
        *,
        credentials: CredentialStore,
        model: str,
        base_url: str,
        timeout_s: float,
    ) -> None:
        self._credentials = credentials
        self._model = model
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s, connect=_CONNECT_TIMEOUT_SECONDS),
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
        api_key = await self._credentials.get_api_key(LLMProviderEnum.XAI)

        try:
            response = await self._send(api_key, body, stream=False)
        except Exception as exc:
            log.warning(
                "xAI completion failed.",
                extra={
                    "provider": self.provider,
                    "model": body["model"],
                    "error_type": type(exc).__name__,
                },
            )
            raise _map_error(exc) from exc

        try:
            payload = response.json()
            choice = payload["choices"][0]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ClientInvalidResponseError(message="xAI returned no completion choices.") from exc

        if not isinstance(content, str) or not content.strip():
            log.error(
                "Provider '%s' returned an empty completion.",
                self.provider,
                extra={"model": body["model"], "finish_reason": choice.get("finish_reason")},
            )
            raise ClientInvalidResponseError(
                message=f"Provider '{self.provider}' returned an empty completion."
            )

        usage = payload.get("usage")
        return LLMResponseDTO(
            content=content,
            provider=self.provider,
            model=payload.get("model") or body["model"],
            finish_reason=choice.get("finish_reason"),
            usage=(
                LLMTokenUsageDTO(
                    prompt_tokens=usage["prompt_tokens"],
                    completion_tokens=usage["completion_tokens"],
                    total_tokens=usage["total_tokens"],
                )
                if isinstance(usage, dict)
                else None
            ),
            metadata={"id": payload.get("id")},
        )

    async def stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        body = self._body(request, stream=True)
        api_key = await self._credentials.get_api_key(LLMProviderEnum.XAI)

        try:
            response = await self._send(api_key, body, stream=True)
        except Exception as exc:
            log.warning(
                "xAI streamed completion failed.",
                extra={
                    "provider": self.provider,
                    "model": body["model"],
                    "error_type": type(exc).__name__,
                },
            )
            raise _map_error(exc) from exc

        try:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == _STREAM_DONE:
                    break
                try:
                    chunk = json.loads(data)
                except ValueError as exc:
                    raise ClientInvalidResponseError(
                        message="xAI sent a stream chunk that isn't JSON."
                    ) from exc
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                finish_reason = choice.get("finish_reason")
                yield LLMStreamChunkDTO(
                    content=delta.get("content") or "",
                    is_final=finish_reason is not None,
                    finish_reason=finish_reason,
                )
        except httpx.HTTPError as exc:
            raise _map_error(exc) from exc
        finally:
            await response.aclose()

    # -- internals -----------------------------------------------------------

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
        if inference.top_p is not None:
            body["top_p"] = inference.top_p
        if inference.max_output_tokens is not None:
            body["max_tokens"] = inference.max_output_tokens
        if request.response_format is not None:
            body["response_format"] = request.response_format
        return body

    @staticmethod
    def _to_messages(messages: tuple[LLMMessageDTO, ...]) -> list[dict[str, str]]:
        return [{"role": message.role.value, "content": message.content} for message in messages]
