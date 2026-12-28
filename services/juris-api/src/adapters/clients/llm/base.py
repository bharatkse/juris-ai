"""
Base LLM client.

Defines the interface implemented by all LLM providers.
"""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import replace
from datetime import UTC, datetime
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.observability.tracing import set_span_attributes, span
from core.completion import note_completion
from core.credentials import KeyUse, record_key_use
from core.deadline import remaining_seconds
from core.dto.clients.llm import (
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.exceptions.client import (
    ClientConfigurationError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientTimeoutError,
)
from core.llm_models import ListedModel
from core.request_context import current_request_context
from core.token_usage import (
    LLM_CALL_ROLES,
    LLMCallStatus,
    LLMCallTokenUsageDTO,
    emit_call_token_usage,
    token_usage_recording,
)
from core.usage import check_request_token_quota, record_llm_usage

log = get_logger(__name__)

# request.metadata key naming the LLM role a call was made for
# (core/llm_roles.py), set by wiring's RoleBoundLLMClient and recorded on
# the call's span as juris.llm.role.
LLM_ROLE_METADATA_KEY = "llm_role"

# finish_reason values meaning the model hit max_tokens (OpenAI-style
# "length"; "max_tokens" as a stop_reason).
OUTPUT_CAP_FINISH_REASONS = frozenset({"length", "max_tokens"})

MAX_LOGGED_ERRORS = 10

T = TypeVar(
    "T",
    bound=BaseModel,
)


def listed_model(model_id: str, created: object) -> ListedModel:
    """One entry of a provider's model list; ``created`` is Unix seconds, if given."""

    at = (
        datetime.fromtimestamp(created, tz=UTC)
        if isinstance(created, int | float) and not isinstance(created, bool) and created > 0
        else None
    )
    return ListedModel(model=model_id, created_at=at)


def _schema_fields(schema: object) -> set[str]:
    """Every property name a JSON schema declares, at any depth."""

    if isinstance(schema, list):
        return set().union(*map(_schema_fields, schema))
    if not isinstance(schema, dict):
        return set()
    names = _schema_fields(list(schema.values()))
    properties = schema.get("properties")
    return names | set(properties) if isinstance(properties, dict) else names


def _validation_errors(exc: ValidationError, response_model: type[BaseModel]) -> list[str]:
    """
    What was wrong with an answer, without quoting it: "type at field.field".
    A key that isn't in our schema was written by the model, so it is "?".
    """

    fields = _schema_fields(response_model.model_json_schema())
    found = {
        f"{error['type']} at "
        + (".".join(p if p in fields else "?" for p in error["loc"] if isinstance(p, str)) or "-")
        for error in exc.errors(include_url=False, include_context=False, include_input=False)
    }
    return sorted(found)[:MAX_LOGGED_ERRORS]


def log_truncated(
    response: LLMResponseDTO, *, request: LLMRequestDTO, response_model: str | None = None
) -> None:
    log.warning(
        "Structured response cut off at the output cap.",
        extra={
            "operation": "llm_output_truncated",
            "provider": response.provider,
            "model": response.model,
            "response_model": response_model,
            "finish_reason": response.finish_reason,
            "max_tokens": request.inference.max_output_tokens,
            "completion_tokens": response.usage.completion_tokens if response.usage else None,
            "reasoning_tokens": response.usage.reasoning_tokens if response.usage else None,
            "content_chars": len(response.content),
        },
    )


def _record_call(
    *,
    request: LLMRequestDTO,
    provider: str,
    model: str,
    usage: LLMTokenUsageDTO | None,
    status: LLMCallStatus,
    started: float,
    key_use: KeyUse,
) -> None:
    """
    Report one call's token usage (llm_call_token_usage). User,
    conversation and turn come from the request context of the task
    making the call; counts only, no text. Nothing is built without a
    recorder.
    """

    if not token_usage_recording():
        return
    context = current_request_context()
    role = request.metadata.get(LLM_ROLE_METADATA_KEY)
    emit_call_token_usage(
        LLMCallTokenUsageDTO(
            user_id=context.user_id if context is not None else None,
            conversation_id=context.conversation_id if context is not None else None,
            request_id=(context.turn_id or context.request_id) if context is not None else None,
            role=role if role in LLM_CALL_ROLES else "internal",
            provider=provider,
            model=model,
            key_source=key_use.source.value if key_use.source is not None else None,
            status=status,
            latency_ms=round((time.perf_counter() - started) * 1000),
            created_at=datetime.now(UTC),
            input_tokens=usage.prompt_tokens if usage is not None else None,
            output_tokens=usage.completion_tokens if usage is not None else None,
            reasoning_tokens=usage.reasoning_tokens if usage is not None else None,
            total_tokens=usage.total_tokens if usage is not None else None,
        )
    )


class LLMClient(ABC):
    """
    Base class for all LLM providers.

    Implementations must be stateless and safe for concurrent use.
    """

    _sends_response_schema: bool = False

    @property
    def sends_response_schema(self) -> bool:
        """
        Whether generate_structured() sends a request's narrower
        response_schema instead of the response model's own schema.
        """

        return self._sends_response_schema

    @property
    @abstractmethod
    def provider(
        self,
    ) -> str:
        """
        Return the provider name.
        """
        raise NotImplementedError

    @property
    @abstractmethod
    def model(
        self,
    ) -> str:
        """
        Return the configured model name.
        """
        raise NotImplementedError

    async def warm_up(self, *, model: str | None = None) -> None:
        """
        Load ``model`` (default: the client's own) ahead of the first real
        call. A no-op here for hosted providers, which have nothing to load.
        """

        return None

    async def aclose(self) -> None:
        """
        Release the client's connections (its provider SDK's HTTP client).
        Called once at application shutdown (review R17); a no-op here for
        clients that hold none.
        """

        return None

    async def validate_key(self) -> None:
        """
        Whether the provider takes the current key: returns, or raises the
        error of a failed call. Listing the models needs a key and uses no
        tokens.
        """

        await self.list_models()

    async def list_models(self) -> list[ListedModel]:
        """
        The models the provider offers with its current key (no tokens
        used). Raises the same sanitized ClientError as a call. Not retried;
        the caller bounds the time.
        """

        raise ClientConfigurationError(message=f"No model list for '{self.provider}'.")

    async def generate(
        self,
        *,
        request: LLMRequestDTO,
    ) -> LLMResponseDTO:
        """
        Generate a text completion.

        Concrete, not abstract: wraps each provider's _generate() with
        call-duration and token-usage instrumentation (juris_ai_llm_call_duration_seconds,
        juris_ai_llm_tokens_total) so every provider gets it once, here,
        rather than each duplicating the same timing code around its
        own _generate(). generate_structured() below calls this
        method (not _generate() directly), so structured calls are
        covered too. stream() is not instrumented the same way --
        LLMStreamChunkDTO carries no usage data, and "duration" means
        something different for a stream (time to first chunk vs.
        total time), so it's left out rather than given a
        half-meaningful number.

        Each call is one OpenTelemetry span, "chat {model}", with the
        GenAI attributes (gen_ai.system, gen_ai.request.model,
        gen_ai.response.model, token usage) and the LLM role when the call
        was made for one. Never the prompt, the answer or a key. stream()
        has no span: nothing in production streams from an LLM client.

        Before the provider is called, the request's token quota is
        checked (core.usage): a call that would take the request past
        TOKEN_QUOTA_PER_REQUEST raises
        RequestTokenQuotaExceededError and is never made.
        """

        requested_model = request.inference.model or self.model
        with span(
            f"chat {requested_model}",
            attributes={
                "gen_ai.operation.name": "chat",
                "gen_ai.system": self.provider,
                "gen_ai.request.model": requested_model,
                "gen_ai.request.temperature": request.inference.temperature,
                "gen_ai.request.max_tokens": request.inference.max_output_tokens,
                "juris.llm.role": request.metadata.get(LLM_ROLE_METADATA_KEY),
            },
        ) as current_span:
            with record_key_use() as key_use:
                response = await self._generate_instrumented(request=request, key_use=key_use)
            set_span_attributes(
                current_span,
                {
                    "gen_ai.response.model": response.model,
                    "gen_ai.response.finish_reasons": response.finish_reason,
                    "gen_ai.usage.input_tokens": (
                        response.usage.prompt_tokens if response.usage else None
                    ),
                    "gen_ai.usage.output_tokens": (
                        response.usage.completion_tokens if response.usage else None
                    ),
                },
            )
            return response

    async def _generate_instrumented(
        self,
        *,
        request: LLMRequestDTO,
        key_use: KeyUse,
    ) -> LLMResponseDTO:
        """One attempt inside generate()'s span: quota check, call, metrics, usage."""

        check_request_token_quota(message.content for message in request.messages)

        start = time.perf_counter()
        response: LLMResponseDTO | None = None

        try:
            response = await self._generate_within_deadline(
                request=request,
            )
            note_completion(
                provider=response.provider,
                model=response.model,
                finish_reason=response.finish_reason,
            )

            return response

        finally:
            # response.provider/response.model, not self.provider/
            # self.model, when available: request.inference.model can
            # override the client's own default model per-call (see
            # wiring/factories/evaluation.py::build_llm_judge(), which
            # always does this) -- self.model would misreport which
            # model an overridden call actually used. Only fall back
            # to the client's own identity when _generate() raised
            # before producing a response to read it from.
            metrics.record_llm_call(
                provider=response.provider if response is not None else self.provider,
                model=response.model if response is not None else self.model,
                duration=time.perf_counter() - start,
                usage=response.usage if response is not None else None,
            )
            # One row per call, ok or failed (llm_call_token_usage).
            # Retries inside the client are one call: only the attempt
            # that answered returns usage.
            _record_call(
                request=request,
                provider=response.provider if response is not None else self.provider,
                model=(
                    response.model
                    if response is not None
                    else request.inference.model or self.model
                ),
                usage=response.usage if response is not None else None,
                status="ok" if response is not None else "error",
                started=start,
                key_use=key_use,
            )

            # The request's total, for the user's token quota
            # (core.usage; read by AIOrchestrator).
            if response is not None and response.usage is not None:
                self._log_tokens(
                    request,
                    provider=response.provider,
                    model=response.model,
                    usage=response.usage,
                    started=start,
                )
                record_llm_usage(
                    provider=response.provider,
                    model=response.model,
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                    key_source=key_use.source.value if key_use.source is not None else None,
                )

    def _log_tokens(
        self,
        request: LLMRequestDTO,
        *,
        provider: str,
        model: str,
        usage: LLMTokenUsageDTO,
        started: float,
    ) -> None:
        # What the provider counted against its per-request cap: the prompt
        # plus the completion it was allowed to use.
        log.info(
            "LLM call tokens.",
            extra={
                "operation": "llm_call_tokens",
                "provider": provider,
                "model": model,
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                # Hidden reasoning, part of completion_tokens (None: not a
                # reasoning model, or the provider didn't say).
                "reasoning_tokens": usage.reasoning_tokens,
                # Prompt-cache reads/writes, part of prompt_tokens (None:
                # the provider doesn't report them).
                "cache_read_tokens": usage.cache_read_tokens,
                "cache_write_tokens": usage.cache_write_tokens,
                "reasoning_effort": request.inference.reasoning_effort,
                "max_tokens": request.inference.max_output_tokens,
                "duration_ms": round((time.perf_counter() - started) * 1000),
            },
        )

    async def _generate_within_deadline(
        self,
        *,
        request: LLMRequestDTO,
    ) -> LLMResponseDTO:
        """
        Run _generate(), cancelling it when the turn deadline is already set.

        A client waits out a 429 before retrying.
        That sleep is inside this call, so a deadline_within() around
        the caller does not stop it, and the lifecycle then drops the
        late decision. wait_for cancels the sleep when the clock is up.

        Cancelling _generate() cancels its HTTP request: httpx closes the
        connection, so the provider sees the client go (tested with a
        socket in tests/unit/adapters/clients/llm/test_call_cancellation.py).
        A call cut off here, or cancelled from outside (the execution
        session's own timeout cancels the graph), is logged at WARNING in
        the call's span, so the line carries the trace_id.
        """

        remaining = remaining_seconds()
        start = time.perf_counter()
        try:
            if remaining is None:
                return await self._generate(request=request)
            return await asyncio.wait_for(
                self._generate(request=request),
                timeout=max(remaining, 0.0),
            )
        except TimeoutError as exc:
            self._log_cut_off(request, start=start, cause="deadline", remaining=remaining)
            raise ClientTimeoutError() from exc
        except asyncio.CancelledError:
            self._log_cut_off(request, start=start, cause="cancelled", remaining=remaining)
            raise

    def _log_cut_off(
        self,
        request: LLMRequestDTO,
        *,
        start: float,
        cause: str,
        remaining: float | None,
    ) -> None:
        log.warning(
            "LLM call cancelled before it finished; its HTTP request was closed.",
            extra={
                "operation": "llm_call_cancelled",
                "provider": self.provider,
                "model": request.inference.model or self.model,
                "llm_role": request.metadata.get(LLM_ROLE_METADATA_KEY),
                # deadline: the turn's deadline ran out in this call;
                # cancelled: the caller cancelled it (an outer timeout).
                "cause": cause,
                "reasoning_effort": request.inference.reasoning_effort,
                "elapsed_ms": round((time.perf_counter() - start) * 1000),
                "deadline_remaining_at_start_s": (
                    round(remaining, 3) if remaining is not None else None
                ),
            },
        )

    @abstractmethod
    async def _generate(
        self,
        *,
        request: LLMRequestDTO,
    ) -> LLMResponseDTO:
        """
        Provider-specific completion generation. Called by generate()
        above, which is what every caller should actually invoke --
        this method exists so instrumentation lives in exactly one
        place (generate()) rather than being duplicated in every
        provider implementation.
        """
        raise NotImplementedError

    async def generate_structured(
        self,
        *,
        request: LLMRequestDTO,
        response_model: type[T],
    ) -> T:
        """
        Generate and validate a structured response.

        The provider is asked for response_model's own schema, or for the
        narrower request.response_schema when the client sends it
        (sends_response_schema: the send_response_schema adapter option).
        LocalLLMClient enforces request.response_schema while decoding by
        its own path. Either way the output is validated into
        response_model.
        """

        log.debug(
            "Generating structured response using provider '%s', "
            "model '%s', response_model='%s'.",
            self.provider,
            self.model,
            response_model.__name__,
        )

        schema = (
            request.response_schema
            if self.sends_response_schema and request.response_schema is not None
            else response_model.model_json_schema()
        )

        structured_request = replace(
            request,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "schema": schema,
                },
            },
        )

        response = await self.generate(
            request=structured_request,
        )

        try:
            result = response_model.model_validate_json(
                response.content,
            )

        except ValidationError as exc:
            if response.finish_reason in OUTPUT_CAP_FINISH_REASONS:
                # Cut off at max_tokens, not a wrong answer: say so, so the
                # cap (the model's max_output_tokens) is what gets looked at.
                log_truncated(response, request=request, response_model=response_model.__name__)
                raise ClientOutputTruncatedError() from None
            # The validation error quotes the answer: not logged, and not
            # chained, since callers log the error raised with its traceback.
            log.error(
                "Failed to validate structured response using '%s'. " "Provider='%s', model='%s'.",
                response_model.__name__,
                self.provider,
                self.model,
                extra={
                    "finish_reason": response.finish_reason,
                    "error_count": exc.error_count(),
                    "errors": _validation_errors(exc, response_model),
                },
            )

            raise ClientInvalidResponseError(
                message="LLM returned an invalid structured response.",
            ) from None

        log.debug(
            "Successfully validated structured response using '%s'.",
            response_model.__name__,
        )

        return result

    async def stream(
        self,
        *,
        request: LLMRequestDTO,
    ) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Stream a completion: the provider's _stream(), recorded as one
        call's usage when it ends (the usage from the final chunk; status
        ok only when the stream ran to its end). Clients that delegate to
        another client's stream() (failover, the role-bound client)
        override this instead, so nothing is recorded twice.
        """

        started = time.perf_counter()
        remaining = remaining_seconds()
        finished = False
        usage: LLMTokenUsageDTO | None = None
        status: LLMCallStatus = "error"
        key_use = KeyUse()
        try:
            async with aclosing(
                self._stream_noting_key(request=request, key_use=key_use)
            ) as chunks:
                async for chunk in chunks:
                    if chunk.usage is not None:
                        usage = chunk.usage
                    finished = finished or chunk.is_final
                    yield chunk
            status = "ok"
        except (asyncio.CancelledError, GeneratorExit):
            # Cancelled, or closed by a consumer that stopped reading.
            if not finished:
                self._log_cut_off(request, start=started, cause="cancelled", remaining=remaining)
            raise
        finally:
            if usage is not None:
                self._log_tokens(
                    request,
                    provider=self.provider,
                    model=request.inference.model or self.model,
                    usage=usage,
                    started=started,
                )
            _record_call(
                request=request,
                provider=self.provider,
                model=request.inference.model or self.model,
                usage=usage,
                status=status,
                started=started,
                key_use=key_use,
            )

    async def _stream_noting_key(
        self, *, request: LLMRequestDTO, key_use: KeyUse
    ) -> AsyncGenerator[LLMStreamChunkDTO, None]:
        """
        _stream() with its key source noted on ``key_use``. The key is read
        before the first chunk, so the note is set around each step only:
        a context var set across a yield would leak into the consumer.
        """

        stream = self._stream(request=request)
        try:
            while True:
                with record_key_use() as step:
                    try:
                        chunk = await anext(stream)
                    except StopAsyncIteration:
                        return
                    finally:
                        # Also when the step raised: a failed stream keeps the
                        # source its client noted before failing.
                        if step.source is not None:
                            key_use.source = step.source
                yield chunk
        finally:
            # A consumer that stops early: closes the response now, not
            # whenever the generator is collected.
            if isinstance(stream, AsyncGenerator):
                await stream.aclose()

    def _stream(
        self,
        *,
        request: LLMRequestDTO,
    ) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        The provider's stream, wrapped by stream(); put the usage on the
        final chunk when the provider sends it.

        Declared without ``async`` deliberately: an ``async def``
        abstract method whose body never ``yield``s (just ``raise``s)
        is inferred by mypy as returning a plain
        ``Coroutine[..., AsyncIterator[...]]``, not an async generator
        -- which then makes every real (``async def`` + ``yield``)
        override look "incompatible" to mypy, and makes
        ``async for chunk in self._llm.stream(...)`` fail typing at
        every call site (confirmed: this broke both
        ``local.py``'s override and ``agents/base.py``'s call before
        this fix). A plain method returning ``AsyncIterator[...]`` is
        exactly what an async-generator-function call site expects,
        and concrete subclasses still implement it as
        ``async def _stream(...)`` with real ``yield`` statements --
        Python itself doesn't require the abstract and concrete
        signatures to match on ``async``-ness, only mypy's shape
        inference cared.
        """
        raise NotImplementedError
