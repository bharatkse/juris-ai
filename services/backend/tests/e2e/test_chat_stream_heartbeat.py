"""
E2E: /chat/stream keeps a slow turn's connection alive (JA-125).

With the agent's model stubbed to take several keep-alive intervals, the
stream must:

- send its first event (`progress`, phase planning) within 2 s;
- then send something (an event or the `: keep-alive` comment) at least
  every 15 s, in practice every CHAT_STREAM_KEEPALIVE_S, until `complete`;
- do so whether chat.provisional_stream is off or on, the setting's own
  events unchanged when on.

ASGITransport hands the client the body only once the app has finished,
so arrival times are taken where the app sends each body chunk: an ASGI
wrapper around the real app (every layer below it is the real stack).
"""

from __future__ import annotations

import asyncio
import dataclasses
import time
from contextlib import AsyncExitStack
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from agentic.agents.base import BaseAgent
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.planning.llm_planner import LLMPlanGenerator
from config.settings import get_settings
from main import app as fastapi_app
from tests.e2e.test_chat_stream import CHAT_MESSAGE, FINAL_ANSWER, _plan, _sse_events

KEEPALIVE_S = 1.0
# The stubbed model takes several keep-alive intervals to answer.
SLOW_MODEL_S = 3.5
FIRST_EVENT_WITHIN_S = 2.0
MAX_GAP_S = 15.0


@pytest.fixture
async def short_keepalive(e2e_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A 1 s keep-alive, and the RAG models loaded first, as the app's startup
    warm-up does before traffic: a cold load in a worker thread holds the
    GIL and stalls the event loop for seconds, which would time the model
    load, not the stream (same as test_turn_deadline.py's short_turn).
    """

    await fastapi_app.state.rag_runtime.warm_up()
    monkeypatch.setattr(get_settings().app, "CHAT_STREAM_KEEPALIVE_S", KEEPALIVE_S)


@pytest.fixture(params=[False, True], ids=["provisional_off", "provisional_on"])
def provisional(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    orchestrator = fastapi_app.state.ai_orchestrator
    snapshot = orchestrator._runtime_config

    async def with_setting():
        return dataclasses.replace(await snapshot(), chat_provisional_stream=request.param)

    monkeypatch.setattr(orchestrator, "_runtime_config", with_setting)
    return bool(request.param)


async def _timed_stream(
    *,
    user: dict,
    conversation_id: str,
) -> tuple[list[tuple[float, str]], str]:
    """(seconds since the request, body chunk) as the app sends them."""

    started = time.monotonic()
    sent: list[tuple[float, str]] = []

    async def timed_app(scope, receive, send):
        async def timed_send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                sent.append((time.monotonic() - started, message["body"].decode()))
            await send(message)

        await fastapi_app(scope, receive, timed_send)

    decision = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        reason="Answering.",
        final_response=FINAL_ANSWER,
    )

    async def slow_reason(self, *, request, context=()):
        await asyncio.sleep(SLOW_MODEL_S)
        return decision

    async def fake_plan_generate(self, *, request):
        return _plan(message=CHAT_MESSAGE)

    async with AsyncExitStack() as stack:
        stack.enter_context(patch.object(LLMPlanGenerator, "generate", fake_plan_generate))
        stack.enter_context(patch.object(BaseAgent, "_reason", slow_reason))
        client = await stack.enter_async_context(
            AsyncClient(transport=ASGITransport(app=timed_app), base_url="http://e2e.testserver")
        )
        started = time.monotonic()
        async with client.stream(
            "POST",
            "/api/v1/chat/stream",
            data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
            headers=user["headers"],
        ) as response:
            assert response.status_code == 200
            body = (await response.aread()).decode("utf-8")

    return sent, body


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_a_slow_turn_streams_progress_and_keep_alives_until_complete(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    hermetic_llm,
    short_keepalive: None,
    provisional: bool,
) -> None:
    sent, body = await _timed_stream(user=registered_user, conversation_id=conversation_id)

    # First event: progress, planning, within 2 s of the request.
    first_at, first = sent[0]
    assert first.startswith("event: progress\n"), first
    assert '"phase":"planning"' in first
    assert first_at <= FIRST_EVENT_WITHIN_S, f"first event after {first_at:.2f}s"

    # Then never quiet for longer than the bound: in practice the interval.
    times = [at for at, _ in sent]
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert max(gaps) <= MAX_GAP_S
    assert max(gaps) <= KEEPALIVE_S + 1.0, f"gaps {gaps}"

    # The slow model's wait was filled with keep-alive comments.
    comments = [chunk for _, chunk in sent if chunk.startswith(":")]
    assert len(comments) >= int(SLOW_MODEL_S / KEEPALIVE_S) - 1
    assert set(comments) == {": keep-alive\n\n"}

    progress = [
        data["phase"]
        for name, data in _sse_events(body, include_progress=True)
        if name == "progress"
    ]
    assert progress[0] == "planning"
    assert "drafting" in progress
    assert progress[-1] == "reviewing"
    # One event per phase change: never the same phase twice in a row.
    assert all(a != b for a, b in zip(progress, progress[1:], strict=False))

    events = _sse_events(body)
    names = [name for name, _ in events]
    assert names[-1] == "complete"
    assert "error" not in names
    working = [data for _, data in events if data.get("metadata", {}).get("status") == "working"]
    # chat.provisional_stream's own progress messages only when it is on.
    assert bool(working) is provisional
