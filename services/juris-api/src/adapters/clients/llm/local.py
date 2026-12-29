"""
The adapter for the local model server, Ollama (its own SDK and API).

It serves the reserved keyless provider: URL, model, timeout, context size
and thinking are the llm.local.* runtime settings, read on every call.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx
from ollama import AsyncClient
from pydantic import BaseModel, ConfigDict, Field

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.registry import AdapterContext, register_adapter
from adapters.observability.logger import get_logger
from core.credentials import KeySourceEnum, note_key_source
from core.dto.clients.llm import (
    LLMMessageDTO,
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.exceptions.client import (
    ClientConnectionError,
    ClientError,
    ClientInvalidResponseError,
    ClientProviderError,
    ClientTimeoutError,
    ProviderErrorDetail,
)
from core.llm_models import LOCAL_PROVIDER, ListedModel
from core.runtime_config import RuntimeConfig

log = get_logger(__name__)

# Qwen3 can still emit a reasoning block with think=False (older Ollama
# builds ignore the flag); it is never part of the answer or the JSON.
_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def _usage(response: Any) -> LLMTokenUsageDTO | None:
    """Ollama's prompt_eval_count/eval_count as usage, when it sent either."""

    if response.prompt_eval_count is None and response.eval_count is None:
        return None
    prompt = response.prompt_eval_count or 0
    completion = response.eval_count or 0
    return LLMTokenUsageDTO(
        prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion
    )


def _nanos_to_ms(value: int | None) -> int | None:
    return None if value is None else round(value / 1_000_000)


def strip_think(content: str) -> str:
    """content without Qwen3 <think>...</think> blocks."""

    return _THINK_BLOCK.sub("", content).strip()


@dataclass(frozen=True, slots=True)
class LocalLLMOptions:
    """
    Everything a call to Ollama is made with. One object, shared by the
    warm-up and every real call, so the warm-up loads the model exactly as
    the first real call needs it (same num_ctx: no reload). Wiring builds
    it per call from the runtime settings (llm.local.*).
    """

    base_url: str | None
    model: str
    timeout_s: float | None = None
    connect_timeout_s: float | None = None
    # Always sent: Ollama's own default is 2048 whatever the model supports.
    num_ctx: int = 32_768
    keep_alive: str | None = None
    think: bool = False


def local_llm_options(config: RuntimeConfig, *, connect_timeout_s: float | None) -> LocalLLMOptions:
    """The Ollama call options for one request's runtime config."""

    return LocalLLMOptions(
        base_url=config.local_base_url,
        model=config.local_model,
        timeout_s=config.local_timeout_s,
        connect_timeout_s=connect_timeout_s,
        num_ctx=config.local_num_ctx,
        keep_alive=config.local_keep_alive,
        think=config.local_think,
    )


class OllamaAdapterOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    connect_timeout_s: float = Field(default=3.0, gt=0)


@register_adapter("ollama")
class LocalLLMClient(LLMClient):
    """
    Local LLM implementation using Ollama.
    """

    options_model: ClassVar[type[BaseModel]] = OllamaAdapterOptions

    @classmethod
    def from_context(cls, context: AdapterContext) -> LocalLLMClient:
        options = OllamaAdapterOptions.model_validate(dict(context.options))
        return cls(
            base_url=context.base_url,
            model=context.model,
            options=lambda: local_llm_options(
                context.runtime(), connect_timeout_s=options.connect_timeout_s
            ),
            list_timeout_seconds=context.spec.check_timeout_s,
            headers=context.spec.extra_headers,
        )

    def __init__(
        self,
        *,
        base_url: str | None,
        model: str,
        keep_alive: str | None = None,
        connect_timeout_seconds: float | None = None,
        options: Callable[[], LocalLLMOptions] | None = None,
        list_timeout_seconds: float = 60.0,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        # Fixed options (tests, scripts) unless ``options`` is given, which
        # is read on every call (runtime settings): a new base URL, model,
        # timeout or context size applies to the next request.
        fixed = LocalLLMOptions(
            base_url=base_url,
            model=model,
            connect_timeout_s=connect_timeout_seconds,
            keep_alive=keep_alive,
        )
        self._options_fn: Callable[[], LocalLLMOptions] = options or (lambda: fixed)
        self._list_timeout_s = list_timeout_seconds
        # The spec's extra_headers.
        self._headers = dict(headers or {})
        # One ollama AsyncClient per (base URL, timeouts), made on first use.
        self._clients: dict[tuple[str | None, float | None, float | None], AsyncClient] = {}

        log.info(
            "Initialized local LLM client with Ollama. " "Base URL: '%s', model: '%s'.",
            base_url,
            model,
        )

    def options(self) -> LocalLLMOptions:
        return self._options_fn()

    @property
    def _client(self) -> AsyncClient:
        """The ollama client for the current options."""

        return self._client_for(self.options())

    def _client_for(self, options: LocalLLMOptions) -> AsyncClient:
        key = (options.base_url, options.timeout_s, options.connect_timeout_s)
        client = self._clients.get(key)
        if client is None:
            # The TCP connect is bounded separately (LLM_LOCAL_CONNECT_TIMEOUT_S),
            # so an unreachable Ollama fails in seconds; the whole call by
            # llm.local.timeout_s, and usually sooner by its caller
            # (planner.timeout_s, the request deadline).
            timeout = (
                httpx.Timeout(options.timeout_s, connect=options.connect_timeout_s)
                if options.timeout_s is not None or options.connect_timeout_s is not None
                else None
            )
            client = AsyncClient(host=options.base_url, timeout=timeout, headers=self._headers)
            self._clients[key] = client
        return client

    def _request_options(self, options: LocalLLMOptions) -> dict[str, Any]:
        return {"num_ctx": options.num_ctx}

    async def list_models(self) -> list[ListedModel]:
        """The models pulled on the server. No dates: Ollama's are pull times."""

        base_url = self.options().base_url
        if not base_url:
            raise ClientConnectionError(message="No local model server is configured.")
        names = await list_ollama_models(
            base_url=base_url, timeout_seconds=self._list_timeout_s, headers=self._headers
        )
        return [ListedModel(model=name) for name in names]

    async def warm_up(self, *, model: str | None = None) -> None:
        """
        Load ``model`` (default: llm.local.model) now: a generate call with
        an empty prompt only loads it (Ollama's documented preload), and
        keep_alive holds it.
        """

        options = self.options()
        await self._client_for(options).generate(
            model=model or options.model,
            prompt="",
            keep_alive=options.keep_alive,
            # Same num_ctx as real calls: loading at Ollama's default
            # context and then at ours made the first real call reload.
            options=self._request_options(options),
        )

    async def aclose(self) -> None:
        # ollama's AsyncClient wraps an httpx.AsyncClient it never closes
        # on its own.
        for client in self._clients.values():
            await client._client.aclose()

    @property
    def provider(
        self,
    ) -> str:
        return LOCAL_PROVIDER

    @property
    def model(
        self,
    ) -> str:
        return self.options().model

    async def _generate(
        self,
        *,
        request: LLMRequestDTO,
    ) -> LLMResponseDTO:
        """
        Generate a completion using the local LLM. Called by
        LLMClient.generate(), which wraps this with call-duration/
        token metrics -- see that method's docstring.
        """

        note_key_source(KeySourceEnum.NONE)

        log.info(
            "Generating completion using provider '%s', model '%s'.",
            self.provider,
            self.model,
        )

        local = self.options()
        inference = request.inference
        model = inference.model or local.model

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": self._to_messages(
                request.messages,
            ),
            "think": local.think,
        }

        if local.keep_alive is not None:
            request_kwargs["keep_alive"] = local.keep_alive

        options: dict[str, Any] = {
            "temperature": inference.temperature,
            **self._request_options(local),
        }

        if inference.top_p is not None:
            options["top_p"] = inference.top_p

        if inference.max_output_tokens is not None:
            options["num_predict"] = inference.max_output_tokens

        if options:
            request_kwargs["options"] = options

        if request.response_format is not None:
            request_kwargs["format"] = self._format(request)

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
            response = await self._client_for(local).chat(
                **request_kwargs,
            )

        except Exception as exc:
            raise self._failed(exc, model=model, operation="local_generate") from None

        content = strip_think(response.message.content or "")

        if not content:
            log.error(
                "Provider '%s' returned an empty completion.",
                self.provider,
                extra={
                    "model": self.model,
                },
            )

            raise ClientInvalidResponseError(
                message=(f"Provider '{self.provider}' " "returned an empty completion."),
            )

        # Ollama's own breakdown: a model load, the prompt (before the
        # first token) and generation. On a CPU host generation dominates
        # (~3.5 tokens/s on the dev host, 2026-12-06).
        log.info(
            "Generated completion using provider '%s'.",
            self.provider,
            extra={
                "operation": "local_llm_timings",
                "model": model,
                "load_ms": _nanos_to_ms(getattr(response, "load_duration", None)),
                "prompt_eval_ms": _nanos_to_ms(getattr(response, "prompt_eval_duration", None)),
                "prompt_eval_count": response.prompt_eval_count,
                "eval_ms": _nanos_to_ms(getattr(response, "eval_duration", None)),
                "eval_count": response.eval_count,
                "total_ms": _nanos_to_ms(getattr(response, "total_duration", None)),
            },
        )

        return LLMResponseDTO(
            content=content,
            provider=self.provider,
            model=model,
            finish_reason=response.done_reason,
            usage=_usage(response),
            metadata={
                "done_reason": response.done_reason,
            },
        )

    async def _stream(
        self,
        *,
        request: LLMRequestDTO,
    ) -> AsyncIterator[LLMStreamChunkDTO]:
        """
        Stream a completion using the local LLM. The done chunk carries
        Ollama's prompt/eval counts as the stream's usage.
        """

        note_key_source(KeySourceEnum.NONE)

        log.info(
            "Starting streamed completion using provider '%s', model '%s'.",
            self.provider,
            self.model,
        )

        local = self.options()
        inference = request.inference
        model = inference.model or local.model

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": self._to_messages(
                request.messages,
            ),
            "stream": True,
            "think": local.think,
        }

        if local.keep_alive is not None:
            request_kwargs["keep_alive"] = local.keep_alive

        options: dict[str, Any] = {
            "temperature": inference.temperature,
            **self._request_options(local),
        }

        if inference.top_p is not None:
            options["top_p"] = inference.top_p

        if inference.max_output_tokens is not None:
            options["num_predict"] = inference.max_output_tokens

        if options:
            request_kwargs["options"] = options

        if request.response_format is not None:
            request_kwargs["format"] = self._format(request)

        try:
            stream = await self._client_for(local).chat(
                **request_kwargs,
            )

            async for chunk in stream:
                content = chunk.message.content or ""

                done = bool(chunk.done)

                if done:
                    log.info(
                        "Completed streamed response using provider '%s'.",
                        self.provider,
                    )

                yield LLMStreamChunkDTO(
                    content=content,
                    is_final=done,
                    finish_reason=chunk.done_reason if done else None,
                    usage=_usage(chunk) if done else None,
                )

        except Exception as exc:
            raise self._failed(exc, model=model, operation="local_stream") from None

    def _failed(self, exc: Exception, *, model: str, operation: str) -> ClientError:
        """
        The client error for a failed Ollama call, logged with the same
        sanitized fields as the hosted providers (provider, model, status,
        error type). Ollama's error text can quote the prompt, which holds
        the user's documents, so it never goes into a log, the error's
        message or its chain.
        """

        status = getattr(exc, "status_code", None)
        detail = ProviderErrorDetail(
            provider=self.provider,
            model=model,
            error_type=type(exc).__name__,
            status_code=status if isinstance(status, int) and status > 0 else None,
        )
        error: ClientError
        if isinstance(exc, TimeoutError):
            error = ClientTimeoutError()
        elif isinstance(exc, ConnectionError):
            error = ClientConnectionError()
        else:
            # ResponseError and anything unexpected.
            error = ClientProviderError(message=detail.summary())
        log.warning(
            "LLM provider call failed.", extra={"operation": operation, **detail.log_fields()}
        )
        return error.with_detail(detail)

    @staticmethod
    def _to_messages(
        messages: tuple[
            LLMMessageDTO,
            ...,
        ],
    ) -> list[dict[str, str]]:
        """
        Convert provider-independent messages into
        the Ollama message format.
        """

        return [
            {
                "role": message.role.value,
                "content": message.content,
            }
            for message in messages
        ]

    def _format(
        self,
        request: LLMRequestDTO,
    ) -> dict[str, Any]:
        """
        Ollama's ``format`` for a structured request.

        Ollama decodes against this schema (review A19), so a narrower
        per-request schema (request.response_schema, e.g. an agent
        decision limited to its own tools) is enforced when present.
        """

        if request.response_schema is not None:
            return request.response_schema

        return self._to_response_format(
            request.response_format or {},
        )

    @staticmethod
    def _to_response_format(
        response_format: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Convert the provider-independent response format into
        Ollama's expected format.

        Ollama accepts a JSON schema directly for structured output,
        whereas the generic LLM request uses the OpenAI-style
        json_schema wrapper.
        """

        if response_format.get("type") != "json_schema":
            return response_format

        json_schema = response_format.get("json_schema")

        if not isinstance(json_schema, dict):
            return response_format

        schema = json_schema.get("schema")

        if not isinstance(schema, dict):
            return response_format

        return schema


@dataclass(frozen=True, slots=True)
class OllamaProbeResult:
    """Outcome of probe_ollama(): never raises, the error is in ``error``."""

    reachable: bool
    model_available: bool
    latency_ms: int | None
    error: str | None = None


async def probe_ollama(
    *,
    base_url: str,
    model: str,
    timeout_seconds: float,
    headers: Mapping[str, str] | None = None,
) -> OllamaProbeResult:
    """
    Check an Ollama server answers and has ``model`` pulled: one GET
    /api/tags, timed. Used by the admin "test connection" action; saves
    nothing and loads no model.
    """

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, headers=headers) as client:
            response = await client.get(f"{base_url.rstrip('/')}/api/tags")
            response.raise_for_status()
            names = {item.get("name") for item in response.json().get("models", [])}
    except (httpx.HTTPError, ValueError) as exc:
        return OllamaProbeResult(
            reachable=False,
            model_available=False,
            latency_ms=None,
            error=f"{type(exc).__name__}: {exc}"[:300],
        )
    latency = round((time.perf_counter() - started) * 1000)
    available = model in names or f"{model}:latest" in names
    return OllamaProbeResult(
        reachable=True,
        model_available=available,
        latency_ms=latency,
        error=None if available else f"Model {model!r} is not pulled on this server.",
    )


async def list_ollama_models(
    *, base_url: str, timeout_seconds: float, headers: Mapping[str, str] | None = None
) -> list[str]:
    """
    The models pulled on an Ollama server: one GET /api/tags (no model
    loaded). Raises ClientConnectionError (no server text) when it can't
    be read.
    """

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, headers=headers) as client:
            response = await client.get(f"{base_url.rstrip('/')}/api/tags")
            response.raise_for_status()
            items = response.json().get("models", [])
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise ClientConnectionError(
            message=f"The local model server's model list could not be read ({type(exc).__name__})."
        ) from None
    return sorted(
        {
            item["name"]
            for item in items
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
    )
