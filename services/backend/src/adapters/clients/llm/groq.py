"""
Groq LLM client.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from dataclasses import replace
from typing import Any

import httpx
from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncGroq,
    AuthenticationError,
    DefaultAsyncHttpxClient,
    InternalServerError,
    PermissionDeniedError,
    RateLimitError,
)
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

# Groq's token-cap text: "... (TPM): Limit 8000, Requested 8882, ...".
# Matched separately: the order isn't something to depend on.
_REQUESTED = re.compile(r"Requested\s+(\d+)")
_LIMIT = re.compile(r"Limit\s+(\d+)")


def _token_numbers(text: str) -> tuple[int | None, int | None]:
    requested = _REQUESTED.search(text)
    limit = _LIMIT.search(text)
    return (
        int(requested.group(1)) if requested else None,
        int(limit.group(1)) if limit else None,
    )


def _too_large(exc: Exception) -> bool:
    """
    A request bigger than the token cap itself, not a per-minute throttle.

    Groq answers that with 413, and sometimes with a 429 whose message
    has Requested > Limit; neither succeeds on retry.
    """

    if getattr(exc, "status_code", None) == 413:
        return True
    requested, limit = _token_numbers(str(exc))
    return requested is not None and limit is not None and requested > limit


def _connect_timed_out(exc: BaseException) -> bool:
    """
    An APITimeoutError raised while connecting (httpx.ConnectTimeout in
    its cause chain): no request reached Groq, so repeating it can't
    bill or answer twice. A read timeout may have been processed and is
    not repeated.
    """

    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, httpx.ConnectTimeout):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


# Groq's 400 codes for a generation that didn't parse into the requested
# format (seen 2026-12-06/08). Sampling failures, not bad requests: Groq's
# documentation says to retry them.
_GENERATION_FAILED_CODES = ("json_validate_failed", "output_parse_failed")


def _json_generation_failed(exc: BaseException) -> bool:
    """A Groq 400 whose code says the model's output didn't parse."""

    return getattr(exc, "status_code", None) == 400 and any(
        code in str(exc) for code in _GENERATION_FAILED_CODES
    )


def _retryable(exc: BaseException) -> bool:
    """Whether _create() may repeat the call that raised ``exc``."""

    if isinstance(exc, APITimeoutError):
        return _connect_timed_out(exc)
    if isinstance(exc, RateLimitError | InternalServerError | APIConnectionError):
        return not _too_large(exc)
    return _json_generation_failed(exc)


def _usage(usage: Any) -> LLMTokenUsageDTO | None:
    """The SDK's CompletionUsage as ours, reasoning tokens included when sent."""

    if usage is None:
        return None
    details = getattr(usage, "completion_tokens_details", None)
    reasoning = getattr(details, "reasoning_tokens", None)
    return LLMTokenUsageDTO(
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        reasoning_tokens=reasoning if isinstance(reasoning, int) else None,
    )


def _chunk_usage(chunk: Any) -> Any:
    """A stream chunk's usage: chunk.usage, or Groq's own x_groq.usage."""

    return getattr(chunk, "usage", None) or getattr(getattr(chunk, "x_groq", None), "usage", None)


def _request_id(exc: BaseException) -> str | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    try:
        value = headers.get("x-request-id") if headers is not None else None
    except AttributeError:
        return None
    return value if isinstance(value, str) else None


def _failure(exc: Exception, *, model: str) -> tuple[ClientError, ProviderErrorDetail]:
    """
    The client error for a failed SDK call, carrying only a sanitized
    ProviderErrorDetail. The provider's body never goes into it: a 4xx/5xx
    body can echo the request (the user's documents) or, on 401/403, part
    of the key. Token-cap numbers are parsed from it, nothing else kept.
    """

    status = getattr(exc, "status_code", None)
    detail = ProviderErrorDetail(
        provider=LLMProviderEnum.GROQ.value,
        model=model,
        error_type=type(exc).__name__,
        status_code=status if isinstance(status, int) else None,
        request_id=_request_id(exc),
    )
    error: ClientError
    if isinstance(exc, APITimeoutError):
        error = ClientTimeoutError()
    elif isinstance(exc, APIConnectionError):
        error = ClientConnectionError()
    elif isinstance(exc, AuthenticationError):
        error = ClientAuthenticationError()
    elif isinstance(exc, PermissionDeniedError):
        error = ClientAuthorizationError()
    elif isinstance(exc, APIStatusError) and _too_large(exc):
        requested, limit = _token_numbers(str(exc))
        error = ClientRequestTooLargeError(
            message=detail.summary(), requested=requested, limit=limit
        )
    elif isinstance(exc, RateLimitError):
        error = ClientRateLimitError()
    elif isinstance(exc, InternalServerError):
        error = ClientServiceUnavailableError(message=detail.summary())
    else:
        error = ClientProviderError(message=detail.summary())
    return error.with_detail(detail), detail


# The SDK insists on an api_key at construction (and reads GROQ_API_KEY
# when given None). It gets this constant instead, which is never sent:
# the _authorizer() hook below replaces the header on every request.
PLACEHOLDER_API_KEY = "unused-per-request-auth"

# The key for the request in flight, set by _create() around one SDK call
# and read by the _authorizer() hook. Context-local: concurrent calls each see their
# own, and it is reset as soon as the call returns. Not passed as
# extra_headers: the SDK logs request options, headers included, at debug
# level (GROQ_LOG=debug); the httpx hook runs after that log line.
_request_api_key: ContextVar[SecretStr | None] = ContextVar("groq_request_api_key", default=None)


def _authorizer(base_url: httpx.URL) -> Callable[[httpx.Request], Awaitable[None]]:
    """
    The httpx request hook that sets the Authorization header from the
    call's key (_request_api_key), on requests to Groq's base URL only.
    The closure holds the base URL, never a key.
    """

    async def authorize(request: httpx.Request) -> None:
        if request.url.host != base_url.host or not request.url.path.startswith(base_url.path):
            return
        key = _request_api_key.get()
        if key is None:
            # Only reachable if the SDK sends a request outside _create();
            # the placeholder is then rejected by Groq as a 401.
            log.warning("Groq request sent without a per-request API key.")
            return
        request.headers["Authorization"] = f"Bearer {key.get_secret_value()}"

    return authorize


class GroqClient(LLMClient):
    """
    Groq implementation of the LLM client.
    """

    def __init__(
        self,
        *,
        credentials: CredentialStore,
        model: str,
        send_response_schema: bool = False,
        timeouts: LLMHTTPTimeouts | None = None,
    ) -> None:
        # No key is held here: each call reads it from ``credentials``
        # (database over env), so a changed key applies on the next call.
        self._credentials = credentials
        # Transport timeouts, sent with every completion (_create); the
        # client's own are the non-streamed ones, for models.list().
        self._timeouts = timeouts if timeouts is not None else LLMHTTPTimeouts()
        http_client = DefaultAsyncHttpxClient()
        self._client = AsyncGroq(
            api_key=PLACEHOLDER_API_KEY,
            max_retries=0,
            http_client=http_client,
            timeout=self._timeouts.for_call(stream=False),
        )
        http_client.event_hooks = {
            "request": [_authorizer(self._client.base_url)],
            "response": [],
        }
        self._model = model
        # settings.llm.GROQ_SEND_RESPONSE_SCHEMA (review A20).
        self._sends_response_schema = send_response_schema

    async def aclose(self) -> None:
        await self._client.close()

    async def _create(self, api_key: SecretStr, **request_kwargs: Any) -> Any:
        """
        chat.completions.create with deadline-bounded retries.

        429 (rate limit), 5xx, connection errors (a connect timeout
        included, not a read timeout) and a failed JSON generation
        (json_validate_failed, output_parse_failed) are retried up to retry.MAX_RETRIES times, waiting retry-after when the
        provider sends it (a failed generation: no wait). A wait that
        would not leave _MIN_ATTEMPT_SECONDS before the deadline is not
        taken: the error is raised at once, so the caller can answer
        with the time that is left. A too-large request is never
        retried here (BaseAgent shrinks it once).

        Each attempt carries the transport timeouts (LLMHTTPTimeouts:
        connect, read, stream idle), separate from the turn's deadline.

        Measured 2026-12-06 on the dev stack: 4 connect timeouts (the
        SDK's 5 s connect limit then, 10 s now; a normal connect is ~25 ms) and 2
        json_validate_failed in ~50 calls, each of which used to end
        the turn with "the model provider took too long" or "is
        unavailable".

        ``api_key`` is the call's key (_api_key()), applied to the request
        by the _authorizer() hook.
        """

        token = _request_api_key.set(api_key)
        try:
            attempt = 0
            while True:
                try:
                    return await self._client.chat.completions.create(
                        **request_kwargs,
                        timeout=self._timeouts.for_call(stream=bool(request_kwargs.get("stream"))),
                    )
                except (APIStatusError, APIConnectionError) as exc:
                    if not _retryable(exc):
                        raise
                    wait = retry_wait(
                        provider=self.provider,
                        exc=exc,
                        attempt=attempt,
                        immediate=_json_generation_failed(exc),
                    )
                    if wait is None:
                        raise
                attempt += 1
                await asyncio.sleep(wait)
        finally:
            _request_api_key.reset(token)

    async def list_models(self) -> list[ListedModel]:
        """
        The models the current key can use, with each one's "created" date
        (no tokens used). Raises the
        same sanitized ClientError as a call (ClientAuthenticationError for
        a rejected key), or LLMCredentialMissingError. Not retried; the
        caller bounds the time.
        """

        api_key = await self._api_key()
        token = _request_api_key.set(api_key)
        try:
            page = await self._client.models.list()
            return [listed_model(model.id, getattr(model, "created", None)) for model in page.data]
        except Exception as exc:
            error, detail = _failure(exc, model=self._model)
            log.warning(
                "LLM provider key check failed.",
                extra={"operation": "groq_list_models", **detail.log_fields()},
            )
            raise error from None
        finally:
            _request_api_key.reset(token)

    async def _api_key(self) -> SecretStr:
        """
        This call's key. Read before the SDK call, outside its error
        mapping, so a missing or undecryptable key surfaces as itself
        (LLMCredentialMissingError, 503) and is never retried.
        """

        # Notes which key (global | env) for this call's usage record.
        return await read_api_key(self._credentials, LLMProviderEnum.GROQ)

    @property
    def provider(
        self,
    ) -> str:
        return "groq"

    @property
    def model(
        self,
    ) -> str:
        return self._model

    async def _generate(
        self,
        *,
        request: LLMRequestDTO,
    ) -> LLMResponseDTO:
        """
        Generate a completion. Called by LLMClient.generate(), which
        wraps this with call-duration/token metrics -- see that
        method's docstring.
        """

        log.info(
            "Generating completion using provider '%s', model '%s'.",
            self.provider,
            self.model,
        )

        inference = request.inference
        model = inference.model or self._model

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": self._to_messages(
                request.messages,
            ),
            "temperature": inference.temperature,
        }

        if inference.top_p is not None:
            request_kwargs["top_p"] = inference.top_p

        if inference.reasoning_effort is not None:
            request_kwargs["reasoning_effort"] = inference.reasoning_effort

        if inference.max_output_tokens is not None:
            request_kwargs["max_tokens"] = inference.max_output_tokens

        if request.response_format is not None:
            request_kwargs["response_format"] = request.response_format

            log.debug(
                "Using structured response format for provider '%s'.",
                self.provider,
            )

        log.info(
            "LLM request details.",
            extra={
                "response_format": request.response_format,
                "message_count": len(request.messages),
            },
        )

        api_key = await self._api_key()

        try:
            response = await self._create(
                api_key,
                **request_kwargs,
            )

        except Exception as exc:
            error, detail = _failure(exc, model=model)
            log.warning(
                "LLM provider call failed.",
                extra={"operation": "groq_generate", **detail.log_fields()},
            )
            # Not chained: the SDK exception carries the provider's body.
            raise error from None

        if not response.choices:
            log.error(
                "Provider '%s' returned no completion choices.",
                self.provider,
            )

            raise ClientInvalidResponseError(
                message="Groq returned no completion choices.",
            )

        choice = response.choices[0]

        content = choice.message.content

        if not content or not content.strip():
            log.error(
                "Provider '%s' returned an empty completion.",
                self.provider,
                extra={
                    "model": self.model,
                    "finish_reason": choice.finish_reason,
                    "response_id": response.id,
                },
            )

            raise ClientInvalidResponseError(
                message=(f"Provider '{self.provider}' returned an empty completion."),
            )

        log.info(
            "Generated completion using provider '%s'. Finish reason: %s.",
            self.provider,
            choice.finish_reason,
        )

        return LLMResponseDTO(
            content=content,
            provider=self.provider,
            model=model,
            finish_reason=choice.finish_reason,
            usage=_usage(response.usage),
            metadata={
                "id": response.id,
            },
        )

    async def _stream(
        self,
        *,
        request: LLMRequestDTO,
    ) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Stream a completion. The final chunk is held until the stream ends
        so it can carry the usage Groq sends on its last chunk
        (x_groq.usage; Groq's SDK has no stream_options).
        """

        log.info(
            "Starting streamed completion using provider '%s', model '%s'.",
            self.provider,
            self.model,
        )

        inference = request.inference
        model = inference.model or self._model

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": self._to_messages(
                request.messages,
            ),
            "temperature": inference.temperature,
            "stream": True,
        }

        if inference.top_p is not None:
            request_kwargs["top_p"] = inference.top_p

        if inference.reasoning_effort is not None:
            request_kwargs["reasoning_effort"] = inference.reasoning_effort

        if inference.max_output_tokens is not None:
            request_kwargs["max_tokens"] = inference.max_output_tokens

        if request.response_format is not None:
            request_kwargs["response_format"] = request.response_format

        api_key = await self._api_key()

        try:
            stream = await self._create(
                api_key,
                **request_kwargs,
            )

            final: LLMStreamChunkDTO | None = None
            usage: LLMTokenUsageDTO | None = None

            async for chunk in stream:
                usage = _usage(_chunk_usage(chunk)) or usage

                if not chunk.choices:
                    continue

                choice = chunk.choices[0]

                if choice.delta is None:
                    continue

                if choice.finish_reason is not None:
                    log.info(
                        "Completed streamed response using provider '%s'. " "Finish reason: %s.",
                        self.provider,
                        choice.finish_reason,
                    )
                    final = LLMStreamChunkDTO(
                        content=choice.delta.content or "",
                        is_final=True,
                        finish_reason=choice.finish_reason,
                    )
                    continue

                yield LLMStreamChunkDTO(content=choice.delta.content or "")

            if final is not None:
                yield replace(final, usage=usage)

        except Exception as exc:
            error, detail = _failure(exc, model=model)
            log.warning(
                "LLM provider call failed.",
                extra={"operation": "groq_stream", **detail.log_fields()},
            )
            # Not chained: the SDK exception carries the provider's body.
            raise error from None

    @staticmethod
    def _to_messages(
        messages: tuple[
            LLMMessageDTO,
            ...,
        ],
    ) -> list[dict[str, str]]:
        """
        Convert provider-independent messages into
        the Groq SDK message format.
        """

        return [
            {
                "role": message.role.value,
                "content": message.content,
            }
            for message in messages
        ]
