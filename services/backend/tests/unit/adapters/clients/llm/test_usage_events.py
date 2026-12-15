"""
Every LLM call reports its token usage once (core/token_usage.py):
generate and stream, ok or failed, with the user, conversation and turn
taken from the request context of the task that made the call. Counts
only. Without a recorder nothing is built.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from unittest.mock import AsyncMock

import httpx
import pytest

from adapters.clients.llm import xai as xai_module
from adapters.clients.llm.base import LLM_ROLE_METADATA_KEY
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.xai import XAIClient
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientError
from core.request_context import bind_request_context
from core.token_usage import LLMCallTokenUsageDTO, install_token_usage_sink, token_usage_recording
from tests.builders.adapters.clients.llm import build_llm_message, build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

BASE_URL = "https://api.x.ai/v1"
PROMPT = "Summarise the lease between Meera Nair and the landlord at 9 Park St"


@pytest.fixture
def events() -> Iterator[list[LLMCallTokenUsageDTO]]:
    recorded: list[LLMCallTokenUsageDTO] = []
    install_token_usage_sink(recorded.append)
    try:
        yield recorded
    finally:
        install_token_usage_sink(None)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xai_module.asyncio, "sleep", AsyncMock())


def _xai(handler, model: str = "grok-4.7") -> XAIClient:
    client = XAIClient(
        credentials=StaticCredentialStore({LLMProviderEnum.XAI: "xai-k"}),
        model=model,
        base_url=BASE_URL,
        timeout_s=10,
    )
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    return client


def _usage(reasoning: int | None = None) -> dict[str, object]:
    usage: dict[str, object] = {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 190}
    if reasoning is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning}
    return usage


def _completion(model: str, reasoning: int | None = None) -> dict[str, object]:
    return {
        "id": "c",
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": _usage(reasoning),
    }


def _request():
    return build_llm_request(messages=(build_llm_message(content=PROMPT),))


async def test_a_generate_call_records_one_event_from_the_request_context(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    client = _xai(lambda r: httpx.Response(200, json=_completion("grok-4.7", reasoning=40)))

    with bind_request_context(request_id="req-1", conversation_id="conv_1") as context:
        context.user_id = "user_a"
        await client.generate(request=_request())

    (event,) = events
    assert (event.user_id, event.conversation_id, event.request_id) == ("user_a", "conv_1", "req-1")
    assert (event.provider, event.model, event.status) == ("xai", "grok-4.7", "ok")
    assert (event.input_tokens, event.output_tokens, event.total_tokens) == (120, 30, 190)
    # A reasoning model's tokens, from completion_tokens_details.
    assert event.reasoning_tokens == 40
    assert event.latency_ms >= 0


async def test_reasoning_tokens_are_none_when_the_provider_sends_none(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    client = _xai(
        lambda r: httpx.Response(200, json=_completion("grok-4.20-0309-non-reasoning")),
        model="grok-4.20-0309-non-reasoning",
    )

    await client.generate(request=_request())

    assert events[0].reasoning_tokens is None


async def test_a_failed_call_records_an_error_event_without_tokens(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    client = _xai(lambda r: httpx.Response(400, json={"error": "bad"}))

    with pytest.raises(ClientError):
        await client.generate(request=_request())

    (event,) = events
    assert event.status == "error"
    assert (event.input_tokens, event.output_tokens, event.total_tokens) == (None, None, None)
    assert event.reasoning_tokens is None


async def test_retried_attempts_are_one_call_with_the_answering_attempt_s_usage(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    responses = iter(
        [
            httpx.Response(429, json={}),
            httpx.Response(503, json={}),
            httpx.Response(200, json=_completion("grok-4.7")),
        ]
    )
    client = _xai(lambda r: next(responses))

    await client.generate(request=_request())

    (event,) = events
    assert (event.status, event.total_tokens) == ("ok", 190)


def _sse(*chunks: dict[str, object] | str) -> httpx.Response:
    lines = []
    for chunk in chunks:
        lines.append(f"data: {chunk if isinstance(chunk, str) else json.dumps(chunk)}")
        lines.append("")
    return httpx.Response(
        200, content="\n".join(lines).encode(), headers={"content-type": "text/event-stream"}
    )


def _delta(content: str | None, finish: str | None = None) -> dict[str, object]:
    return {"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}]}


async def test_a_stream_asks_for_usage_and_records_it_from_the_last_chunk(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    bodies: list[dict[str, object]] = []

    def server(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _sse(
            _delta("Yes"),
            _delta(None, "stop"),
            # xAI's usage chunk: after the finish_reason, no choices.
            {"choices": [], "usage": _usage(reasoning=12)},
            "[DONE]",
        )

    client = _xai(server)

    with bind_request_context(request_id="req-s") as context:
        context.user_id = "user_s"
        chunks = [chunk async for chunk in client.stream(request=_request())]

    assert bodies[0]["stream_options"] == {"include_usage": True}
    assert [chunk.content for chunk in chunks] == ["Yes", ""]
    assert chunks[-1].is_final and chunks[-1].usage is not None
    (event,) = events
    assert (event.user_id, event.request_id, event.status) == ("user_s", "req-s", "ok")
    assert (event.total_tokens, event.reasoning_tokens) == (190, 12)


async def test_a_stream_that_fails_records_an_error_event(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    client = _xai(lambda r: httpx.Response(400, json={}))

    with pytest.raises(ClientError):
        async for _ in client.stream(request=_request()):
            pass

    (event,) = events
    assert (event.status, event.total_tokens) == ("error", None)


async def test_a_groq_stream_records_the_usage_groq_sends_on_its_last_chunk(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    def chunk(content: str | None, finish: str | None = None, usage=None) -> dict[str, object]:
        body: dict[str, object] = {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "openai/gpt-oss-120b",
            "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}],
        }
        if usage is not None:
            body["x_groq"] = {"id": "x", "usage": usage}
        return body

    client = GroqClient(
        credentials=StaticCredentialStore({LLMProviderEnum.GROQ: "gsk"}),
        model="openai/gpt-oss-120b",
    )
    client._client._client._transport = httpx.MockTransport(
        lambda r: _sse(chunk("Hi"), chunk(None, "stop", usage=_usage(reasoning=7)), "[DONE]")
    )

    chunks = [c async for c in client.stream(request=_request())]

    assert chunks[-1].is_final
    (event,) = events
    assert (event.provider, event.total_tokens, event.reasoning_tokens) == ("groq", 190, 7)


async def test_concurrent_requests_record_their_own_user(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    """Two users' turns in flight at once: each call is attributed to its own."""

    both = asyncio.Event()
    arrived = 0

    async def server(request: httpx.Request) -> httpx.Response:
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both.set()
        await asyncio.wait_for(both.wait(), timeout=5)
        return httpx.Response(200, json=_completion("grok-4.7"))

    client = _xai(server)

    async def turn(user: str, request_id: str) -> None:
        with bind_request_context(request_id=request_id, conversation_id=f"conv-{user}") as ctx:
            ctx.user_id = user
            await client.generate(request=_request())

    await asyncio.gather(turn("user_a", "req-a"), turn("user_b", "req-b"))

    assert sorted((e.user_id, e.conversation_id, e.request_id) for e in events) == [
        ("user_a", "conv-user_a", "req-a"),
        ("user_b", "conv-user_b", "req-b"),
    ]


async def test_an_event_holds_no_text(events: list[LLMCallTokenUsageDTO]) -> None:
    client = _xai(lambda r: httpx.Response(200, json=_completion("grok-4.7")))

    await client.generate(request=_request())

    assert PROMPT not in repr(events[0])


async def test_a_call_outside_any_role_is_internal_and_a_role_s_call_is_named(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    client = _xai(lambda r: httpx.Response(200, json=_completion("grok-4.7")))

    await client.generate(request=_request())
    await client.generate(
        request=build_llm_request(
            messages=(build_llm_message(content="x"),),
            metadata={LLM_ROLE_METADATA_KEY: "routing"},
        )
    )

    assert [event.role for event in events] == ["internal", "routing"]


async def test_a_resumed_turn_s_calls_are_recorded_under_the_original_turn(
    events: list[LLMCallTokenUsageDTO],
) -> None:
    client = _xai(lambda r: httpx.Response(200, json=_completion("grok-4.7")))

    with bind_request_context(request_id="approval-req") as context:
        context.turn_id = "original-turn"
        await client.generate(request=_request())

    assert events[0].request_id == "original-turn"


async def test_without_a_recorder_a_call_builds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from adapters.clients.llm import base as base_module

    built = AsyncMock()
    monkeypatch.setattr(base_module, "LLMCallTokenUsageDTO", built)
    client = _xai(lambda r: httpx.Response(200, json=_completion("grok-4.7")))

    assert not token_usage_recording()
    await client.generate(request=_request())

    built.assert_not_called()
