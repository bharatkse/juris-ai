"""
BaseLLMClient: what every LLM API called over HTTP shares. An adapter adds
only its API's shape (_body, _parse, _parse_stream, _listed) and, where the
API differs, a hook.

- Driven by the provider's spec: name, URL, timeouts, effort parameter.
- The API key is read from the CredentialStore on every call (database over
  env var) and sent as that request's header. The client and its
  httpx.AsyncClient hold no key. A provider with needs_key false sends none.
- Retries: 429, 5xx and connection failures, a connect timeout included (no
  request reached the provider), within the turn's deadline (retry.py). A
  read timeout may have been processed and is not repeated. A streamed call
  is retried only before its first chunk.
- Transport timeouts per request (LLMHTTPTimeouts), separate from the turn's
  deadline, which cancels the call, and so closes its connection
  (LLMClient._generate_within_deadline, which also logs llm_call_cancelled).
- Redirects are followed only to the same scheme, host and port. Any other
  is ClientRedirectError, not retried: neither the key nor the prompt goes
  there, and only the target's host is logged.
- Errors map onto the core ClientError hierarchy with only a sanitized
  ProviderErrorDetail (status, error type, request id). No provider body is
  logged, kept or chained: it can echo the request (the user's documents) or
  part of the key.

Metrics, spans, token usage and the per-request quota are LLMClient's.
"""

from __future__ import annotations

import asyncio
import json
from abc import abstractmethod
from collections.abc import AsyncIterator, Iterable
from typing import Any, ClassVar, Self

import httpx
from pydantic import BaseModel, SecretStr

from adapters.clients.llm.base import OUTPUT_CAP_FINISH_REASONS, LLMClient, log_truncated
from adapters.clients.llm.registry import AdapterContext
from adapters.clients.llm.retry import retry_wait
from adapters.observability.logger import get_logger
from core.credentials import KeySourceEnum, note_key_source, read_api_key
from core.dto.clients.llm import (
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
)
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRedirectError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
    ProviderErrorDetail,
)
from core.llm_models import ListedModel

log = get_logger(__name__)


class ProviderStatusError(httpx.HTTPStatusError):
    """A non-2xx answer; carries the response for retry-after."""


class RedirectRefusedError(ProviderStatusError):
    """A redirect that leaves the provider's own scheme, host and port."""

    def __init__(self, target: httpx.URL, *, response: httpx.Response) -> None:
        super().__init__("redirect refused", request=response.request, response=response)
        self.host = target.host


# A same-origin chain longer than this is a loop.
_MAX_REDIRECTS = 5


def _origin(url: httpx.URL) -> tuple[str, str, int | None, bytes]:
    # userinfo too: httpx would send it in place of the key.
    return url.scheme, url.host, url.port, url.userinfo


class NoOptions(BaseModel):
    """An adapter with no options of its own."""

    model_config = {"extra": "forbid", "frozen": True}


def set_path(body: dict[str, Any], path: str, value: Any) -> None:
    """``body["a"]["b"] = value`` for the path "a.b", creating what is missing."""

    *parents, last = path.split(".")
    for parent in parents:
        body = body.setdefault(parent, {})
    body[last] = value


def response_schema(request: LLMRequestDTO) -> dict[str, Any] | None:
    """The JSON Schema generate_structured() put in response_format."""

    wrapper = (request.response_format or {}).get("json_schema")
    schema = wrapper.get("schema") if isinstance(wrapper, dict) else None
    return schema if isinstance(schema, dict) else None


class BaseLLMClient(LLMClient):
    options_model: ClassVar[type[BaseModel]] = NoOptions

    # The API's shape.
    completions_path: ClassVar[str]
    models_path: ClassVar[str]
    request_id_header: ClassVar[str] = "x-request-id"
    # Whether a structured answer that reached the output cap is always cut
    # off, even when what came parses or is empty (hidden reasoning can use
    # the whole cap). Otherwise only when it doesn't validate.
    cap_always_truncates: ClassVar[bool] = False

    def __init__(self, context: AdapterContext) -> None:
        self._context = context
        self._provider = context.provider
        self._model = context.model
        self._http = httpx.AsyncClient(
            base_url=context.base_url.rstrip("/"),
            # Set again on every completion; these are list_models()'s.
            timeout=context.timeouts.for_call(stream=False),
        )

    @classmethod
    def from_context(cls, context: AdapterContext) -> Self:
        return cls(context)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(provider={self._provider!r}, model={self._model!r})"

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- what an adapter provides ------------------------------------------------

    @abstractmethod
    def _body(self, request: LLMRequestDTO, *, stream: bool) -> dict[str, Any]:
        """The completion request's JSON, without the reasoning effort (_with_effort)."""

    @abstractmethod
    def _parse(self, payload: Any, *, requested_model: str) -> LLMResponseDTO:
        """An answer; KeyError/IndexError/TypeError when it isn't the API's shape."""

    @abstractmethod
    def _parse_stream(self, events: AsyncIterator[Any]) -> AsyncIterator[LLMStreamChunkDTO]:
        """The server-sent events (parsed JSON) as chunks; the last is final, with usage."""

    @abstractmethod
    def _listed(self, payload: Any) -> tuple[Iterable[ListedModel], dict[str, Any] | None]:
        """One page of the model list, and the next page's query (None: the last)."""

    # -- hooks, for an API that differs --------------------------------------------

    def _headers(self, api_key: SecretStr | None) -> dict[str, str]:
        if api_key is None:
            return {}
        return {"Authorization": f"Bearer {api_key.get_secret_value()}"}

    def _models_query(self) -> dict[str, Any]:
        return {}

    def _answer_text(self, content: str, request: LLMRequestDTO) -> str:
        """A structured answer, undone from whatever _body() did to its schema."""

        return content

    def _retry_status(self, response: httpx.Response) -> bool:
        """Whether a non-2xx answer may be tried again."""

        return response.status_code == 429 or response.status_code >= 500

    def _retry_at_once(self, response: httpx.Response) -> bool:
        """A retry that needs no wait (a sampling failure)."""

        return False

    def _classify(
        self, response: httpx.Response, detail: ProviderErrorDetail
    ) -> ClientError | None:
        """The error for an answer only this API gives; None: by its status."""

        return None

    # -- calls ---------------------------------------------------------------------

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        model = request.inference.model or self._model
        body = self._with_effort(self._body(request, stream=False), request)
        # Before the error mapping below: a missing key surfaces as itself.
        api_key = await self._api_key()
        try:
            answer = await self._send(api_key, body, stream=False)
        except Exception as exc:
            raise self._failed(exc, model=model, operation="generate") from None
        try:
            response = self._parse(answer.json(), requested_model=model)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ClientInvalidResponseError(
                message=f"Provider '{self.provider}' returned no completion."
            ) from None

        structured = request.response_format is not None
        empty = not response.content.strip()
        # Nothing written before the cap: hidden reasoning used all of it.
        if response.finish_reason in OUTPUT_CAP_FINISH_REASONS and (
            empty or (structured and self.cap_always_truncates)
        ):
            log_truncated(response, request=request)
            raise ClientOutputTruncatedError()
        if empty:
            log.error(
                "Provider '%s' returned an empty completion.",
                self.provider,
                extra={"model": response.model, "finish_reason": response.finish_reason},
            )
            raise ClientInvalidResponseError(
                message=f"Provider '{self.provider}' returned an empty completion."
            )
        if not structured:
            return response
        return LLMResponseDTO(
            content=self._answer_text(response.content, request),
            provider=response.provider,
            model=response.model,
            finish_reason=response.finish_reason,
            usage=response.usage,
            metadata=response.metadata,
        )

    async def _stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        if not self._context.spec.streaming:
            whole = await self._generate(request=request)
            yield LLMStreamChunkDTO(
                content=whole.content,
                is_final=True,
                finish_reason=whole.finish_reason,
                usage=whole.usage,
            )
            return
        model = request.inference.model or self._model
        body = self._with_effort(self._body(request, stream=True), request)
        api_key = await self._api_key()
        try:
            answer = await self._send(api_key, body, stream=True)
        except Exception as exc:
            raise self._failed(exc, model=model, operation="stream") from None
        try:
            async for chunk in self._parse_stream(self._events(answer)):
                yield chunk
        except httpx.HTTPError as exc:
            raise self._failed(exc, model=model, operation="stream") from None
        finally:
            await answer.aclose()

    async def validate_key(self) -> None:
        url = self._context.spec.validate_url
        if url is None:
            await super().validate_key()
            return
        api_key = await self._api_key()
        try:
            await self._get(url, api_key)
        except Exception as exc:
            raise self._failed(exc, model=self._model, operation="validate_key") from None

    async def list_models(self) -> list[ListedModel]:
        api_key = await self._api_key()
        listed: list[ListedModel] = []
        query: dict[str, Any] | None = self._models_query()
        try:
            while query is not None:
                answer = await self._get(self.models_path, api_key, params=query)
                page, query = self._listed(answer.json())
                listed.extend(page)
            return listed
        except Exception as exc:
            raise self._failed(exc, model=self._model, operation="list_models") from None

    # -- internals -------------------------------------------------------------------

    def _with_effort(self, body: dict[str, Any], request: LLMRequestDTO) -> dict[str, Any]:
        effort = request.inference.reasoning_effort
        if effort is not None:
            set_path(body, self._context.spec.reasoning_effort_param, effort)
        return body

    def _request_headers(self, api_key: SecretStr | None) -> httpx.Headers:
        """The spec's extra_headers, under the adapter's own (key, API version)."""

        headers = httpx.Headers(self._context.spec.extra_headers)
        headers.update(self._headers(api_key))
        return headers

    async def _get(
        self, url: str, api_key: SecretStr | None, *, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        request = self._http.build_request(
            "GET", url, params=params, headers=self._request_headers(api_key)
        )
        response = await self._open(request, stream=False)
        if not response.is_success:
            raise self._status_error(request, response)
        return response

    async def _open(self, request: httpx.Request, *, stream: bool) -> httpx.Response:
        """
        Send ``request``, following redirects within its own origin only.
        httpx would drop the key for another host, but still send the prompt.
        """

        origin = _origin(request.url)
        for _ in range(_MAX_REDIRECTS):
            response = await self._http.send(request, stream=stream, follow_redirects=False)
            following = response.next_request
            if following is None:
                return response
            await response.aclose()
            if _origin(following.url) != origin:
                raise RedirectRefusedError(following.url, response=response)
            request = following
        raise self._status_error(request, response)

    async def _api_key(self) -> SecretStr | None:
        """This call's key; notes whose it is for the call's usage record."""

        if not self._context.spec.needs_key:
            note_key_source(KeySourceEnum.NONE)
            return None
        return await read_api_key(self._context.credentials, self._provider)

    async def _events(self, response: httpx.Response) -> AsyncIterator[Any]:
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                return
            try:
                yield json.loads(data)
            except ValueError:
                raise ClientInvalidResponseError(
                    message=f"Provider '{self.provider}' sent a stream event that isn't JSON."
                ) from None

    async def _send(
        self, api_key: SecretStr | None, body: dict[str, Any], *, stream: bool
    ) -> httpx.Response:
        """
        POST the completion, retrying within the deadline. A streamed
        response is returned open; the caller closes it.
        """

        attempt = 0
        while True:
            request = self._http.build_request(
                "POST",
                self.completions_path,
                json=body,
                headers=self._request_headers(api_key),
                timeout=self._context.timeouts.for_call(stream=stream),
            )
            try:
                response = await self._open(request, stream=stream)
                if response.is_success:
                    return response
                await response.aread()
                await response.aclose()
                raise self._status_error(request, response)
            except (ProviderStatusError, httpx.RequestError) as exc:
                if not self._retryable(exc):
                    raise
                wait = retry_wait(
                    provider=self.provider,
                    exc=exc,
                    attempt=attempt,
                    immediate=isinstance(exc, ProviderStatusError)
                    and self._retry_at_once(exc.response),
                )
                if wait is None:
                    raise
            attempt += 1
            await asyncio.sleep(wait)

    def _status_error(
        self, request: httpx.Request, response: httpx.Response
    ) -> ProviderStatusError:
        return ProviderStatusError(
            f"{self.provider} returned {response.status_code}", request=request, response=response
        )

    def _retryable(self, exc: Exception) -> bool:
        if isinstance(exc, RedirectRefusedError):
            return False
        if isinstance(exc, ProviderStatusError):
            return self._retry_status(exc.response) or self._retry_at_once(exc.response)
        if isinstance(exc, httpx.TimeoutException):
            return isinstance(exc, httpx.ConnectTimeout)
        return isinstance(exc, httpx.RequestError)

    def _failed(self, exc: Exception, *, model: str, operation: str) -> ClientError:
        """The client error for a failed call, logged with only a sanitized detail."""

        response = exc.response if isinstance(exc, ProviderStatusError) else None
        detail = ProviderErrorDetail(
            provider=self.provider,
            model=model,
            error_type=type(exc).__name__,
            status_code=response.status_code if response is not None else None,
            request_id=(
                response.headers.get(self.request_id_header) if response is not None else None
            ),
        )
        fields = {"operation": f"{self.provider}_{operation}", **detail.log_fields()}
        if isinstance(exc, RedirectRefusedError):
            fields["redirect_host"] = exc.host
        log.warning("LLM provider call failed.", extra=fields)
        return self._error(exc, response, detail).with_detail(detail)

    def _error(
        self, exc: Exception, response: httpx.Response | None, detail: ProviderErrorDetail
    ) -> ClientError:
        if response is None:
            if isinstance(exc, httpx.TimeoutException):
                return ClientTimeoutError()
            if isinstance(exc, httpx.RequestError):
                return ClientConnectionError()
            return ClientProviderError(message=detail.summary())
        if isinstance(exc, RedirectRefusedError):
            return ClientRedirectError(provider=self.provider, host=exc.host)
        special = self._classify(response, detail)
        if special is not None:
            return special
        status = response.status_code
        if status == 401:
            return ClientAuthenticationError()
        if status == 403:
            return ClientAuthorizationError()
        if status == 429:
            return ClientRateLimitError()
        if status == 413:
            return ClientRequestTooLargeError(message=detail.summary())
        if status >= 500:
            return ClientServiceUnavailableError(message=detail.summary())
        return ClientProviderError(message=detail.summary())


def int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
