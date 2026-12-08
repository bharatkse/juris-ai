"""
Groq LLM client.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncGroq,
    AuthenticationError,
    InternalServerError,
    RateLimitError,
)

from adapters.clients.helper import map_exception
from adapters.clients.llm.base import LLMClient
from adapters.observability.logger import get_logger
from core.deadline import remaining_seconds
from core.dto.clients.llm import (
    LLMMessageDTO,
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientConnectionError,
    ClientInvalidResponseError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
)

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


def _status_error(exc: Exception) -> Exception:
    """Map a Groq 4xx. A token-cap 413 is not a generic provider failure."""

    text = str(exc)
    if _too_large(exc):
        requested, limit = _token_numbers(text)
        return ClientRequestTooLargeError(message=text, requested=requested, limit=limit)
    return ClientProviderError(message=text)


def _rate_limit_error(exc: Exception) -> Exception:
    if _too_large(exc):
        return _status_error(exc)
    return ClientRateLimitError()


def _retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    value = headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        return None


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


# Retries are done here, not by the SDK: the SDK sleeps through any
# retry-after (19 s observed on 2026-12-04) whether or not the turn has
# that long left. Here a wait is taken only if it, plus one useful
# attempt, fits in core.deadline.remaining_seconds().
_MAX_RETRIES = 2
_BACKOFF_SECONDS = (1.0, 2.0)
_MIN_ATTEMPT_SECONDS = 3.0
# Upper bound on one wait when no deadline is set (e.g. scripts).
_NO_DEADLINE_MAX_WAIT_SECONDS = 30.0


def _retry_wait(exc: Exception, attempt: int) -> float | None:
    """
    Seconds to wait before retry number attempt + 1, or None when the
    retry budget or the deadline is used up (the caller re-raises).
    """

    retry_after = _retry_after_seconds(exc)
    wait = (
        0.0
        if _json_generation_failed(exc)
        else retry_after
        if retry_after is not None
        else _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
    )
    left = remaining_seconds()
    budget = left if left is not None else _NO_DEADLINE_MAX_WAIT_SECONDS
    if attempt + 1 > _MAX_RETRIES or wait + _MIN_ATTEMPT_SECONDS > budget:
        log.warning(
            "Groq call not retried: retry budget or deadline exhausted.",
            extra={
                "operation": "groq_retry_skipped",
                "error_type": type(exc).__name__,
                "attempt": attempt + 1,
                "retry_after_seconds": retry_after,
                "time_left_seconds": None if left is None else round(left, 1),
            },
        )
        return None
    log.warning(
        "Groq call failed; retrying within the deadline.",
        extra={
            "operation": "groq_retry",
            "error_type": type(exc).__name__,
            "attempt": attempt + 1,
            "wait_seconds": wait,
            "time_left_seconds": None if left is None else round(left, 1),
        },
    )
    return wait


class GroqClient(LLMClient):
    """
    Groq implementation of the LLM client.
    """

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        send_response_schema: bool = False,
    ) -> None:
        self._client = AsyncGroq(
            api_key=api_key,
            max_retries=0,
        )
        self._model = model
        # settings.llm.GROQ_SEND_RESPONSE_SCHEMA (review A20).
        self._sends_response_schema = send_response_schema

    async def aclose(self) -> None:
        await self._client.close()

    async def _create(self, **request_kwargs: Any) -> Any:
        """
        chat.completions.create with deadline-bounded retries.

        429 (rate limit), 5xx, connection errors (a connect timeout
        included, not a read timeout) and a failed JSON generation
        (json_validate_failed, output_parse_failed) are retried up to _MAX_RETRIES times, waiting retry-after when the
        provider sends it (a failed generation: no wait). A wait that
        would not leave _MIN_ATTEMPT_SECONDS before the deadline is not
        taken: the error is raised at once, so the caller can answer
        with the time that is left. A too-large request is never
        retried here (BaseAgent shrinks it once).

        Measured 2026-12-06 on the dev stack: 4 connect timeouts (the
        SDK's 5 s connect limit; a normal connect is ~25 ms) and 2
        json_validate_failed in ~50 calls, each of which used to end
        the turn with "the model provider took too long" or "is
        unavailable".
        """

        attempt = 0
        while True:
            try:
                return await self._client.chat.completions.create(**request_kwargs)
            except (APIStatusError, APIConnectionError) as exc:
                if not _retryable(exc):
                    raise
                wait = _retry_wait(exc, attempt)
                if wait is None:
                    raise
            attempt += 1
            await asyncio.sleep(wait)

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

        try:
            response = await self._create(
                **request_kwargs,
            )

        except Exception as exc:
            log.exception(
                "Failed to generate completion using provider '%s', model '%s'.",
                self.provider,
                self.model,
            )

            raise map_exception(
                exc=exc,
                mappings={
                    AuthenticationError: lambda _: ClientAuthenticationError(),
                    RateLimitError: _rate_limit_error,
                    APITimeoutError: lambda _: ClientTimeoutError(),
                    APIConnectionError: lambda _: ClientConnectionError(),
                    # 5xx, before the APIStatusError catch-all (4xx).
                    InternalServerError: lambda e: ClientServiceUnavailableError(
                        message=str(e),
                    ),
                    APIStatusError: _status_error,
                },
                default=lambda e: ClientProviderError(
                    message=str(e),
                ),
            ) from exc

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
            usage=(
                LLMTokenUsageDTO(
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                )
                if response.usage
                else None
            ),
            metadata={
                "id": response.id,
            },
        )

    async def stream(
        self,
        *,
        request: LLMRequestDTO,
    ) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Stream a completion.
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

        if inference.max_output_tokens is not None:
            request_kwargs["max_tokens"] = inference.max_output_tokens

        if request.response_format is not None:
            request_kwargs["response_format"] = request.response_format

        try:
            stream = await self._create(
                **request_kwargs,
            )

            async for chunk in stream:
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

                yield LLMStreamChunkDTO(
                    content=choice.delta.content or "",
                    is_final=choice.finish_reason is not None,
                    finish_reason=choice.finish_reason,
                )

        except Exception as exc:
            log.exception(
                "Failed to stream completion using provider '%s', model '%s'.",
                self.provider,
                self.model,
            )

            raise map_exception(
                exc=exc,
                mappings={
                    AuthenticationError: lambda _: ClientAuthenticationError(),
                    RateLimitError: _rate_limit_error,
                    APITimeoutError: lambda _: ClientTimeoutError(),
                    APIConnectionError: lambda _: ClientConnectionError(),
                    # 5xx, before the APIStatusError catch-all (4xx).
                    InternalServerError: lambda e: ClientServiceUnavailableError(
                        message=str(e),
                    ),
                    APIStatusError: _status_error,
                },
                default=lambda e: ClientProviderError(
                    message=str(e),
                ),
            ) from exc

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
