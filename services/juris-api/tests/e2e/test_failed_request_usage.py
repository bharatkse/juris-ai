"""
E2E: every LLM call a chat request makes is recorded, once, whether the
request succeeds, fails partway, is refused by the request token quota,
or is cancelled by a client disconnecting from /chat/stream (review R19).

Usage is recorded per call, where the call is made (LLMClient.generate()
reports it to the app's TokenUsageRecorder), not per response: a request
that raises or is cancelled has already recorded the calls it made. Each
call is one llm_call_token_usage row on the request's id; the remote
calls' tokens also reach the user's quota counters. A call the per-request
quota refuses is never made, so it has no row. Provider calls are stubbed
at each client's _generate(), as in test_token_usage.py.

Requires the real Postgres/Redis services with migrations applied. Run via
`make test-e2e`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from httpx import AsyncClient

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.openai_compatible import OpenAICompatibleClient
from agentic.guardrails.service import OutputGuardrailService
from config.settings import get_settings
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO, LLMTokenUsageDTO
from core.quota import quota_call
from tests.e2e.token_usage_helpers import call_count, call_rows, eventually, quota_used

# Captured at import, before the hermetic_llm fixture replaces it.
REAL_GENERATE = LLMClient.generate

PLANNER = "ExecutionPlanResponseSchema"
PLANNER_USAGE = LLMTokenUsageDTO(prompt_tokens=1000, completion_tokens=200, total_tokens=1200)
AGENT_USAGE = LLMTokenUsageDTO(prompt_tokens=700, completion_tokens=100, total_tokens=800)
MESSAGE = "What is an FIR?"

PLAN = {
    "intent": "general",
    "mode": "sequential",
    "steps": [
        {
            "id": "step-1",
            "agent": "legal",
            "instruction": "Answer the question.",
            "depends_on": [],
            "stage": 1,
            "arguments": {},
        }
    ],
    "metadata": {},
}
DECISION = {
    "decision_type": "final",
    "final_response": "An FIR is the first information report of a cognizable offence.",
}


class _Provider:
    """Stands in for Groq and Ollama. hold_agent parks the agent's call."""

    def __init__(self) -> None:
        self.calls: list[str | None] = []
        # (provider, total tokens) of each call answered.
        self.answered: list[tuple[str, int]] = []
        self.hold_agent: asyncio.Event | None = None
        self.agent_waiting = asyncio.Event()
        self.planner_usage = PLANNER_USAGE

    async def generate(self, client: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        schema = (request.response_format or {}).get("json_schema", {}).get("name")

        if schema != PLANNER and self.hold_agent is not None:
            self.agent_waiting.set()
            await self.hold_agent.wait()

        content, usage = (
            (PLAN, self.planner_usage) if schema == PLANNER else (DECISION, AGENT_USAGE)
        )
        self.calls.append(schema)
        self.answered.append((client.provider, usage.total_tokens or 0))

        return LLMResponseDTO(
            content=json.dumps(content),
            provider=client.provider,
            model=client.model,
            usage=usage,
        )

    @property
    def total(self) -> int:
        return sum(tokens for _, tokens in self.answered)

    @property
    def counted(self) -> int:
        return sum(tokens for provider, tokens in self.answered if quota_call(provider=provider))


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> _Provider:
    provider = _Provider()

    async def _generate(self, *, request):
        return await provider.generate(self, request=request)

    monkeypatch.setattr(LLMClient, "generate", REAL_GENERATE)
    monkeypatch.setattr(OpenAICompatibleClient, "_generate", _generate)
    monkeypatch.setattr(LocalLLMClient, "_generate", _generate)
    return provider


@pytest.fixture(autouse=True)
def _rate_limit_on() -> None:
    assert get_settings().rate_limit.RATE_LIMIT_ENABLED, "these tests need RATE_LIMIT_ENABLED"


async def _recorded(user_id: str, provider: _Provider, *, rows: int) -> None:
    """``rows`` call rows, on one request id, with the answered calls' tokens."""

    assert await eventually(lambda: call_count(user_id), rows) == rows
    recorded = await call_rows(user_id)
    assert len({row.request_id for row in recorded}) == 1
    assert sum(row.total_tokens or 0 for row in recorded) == provider.total
    expected = {"daily": provider.counted, "weekly": provider.counted}
    assert await eventually(lambda: quota_used(user_id), expected) == expected


async def test_a_successful_request_is_recorded_once(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
) -> None:
    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": MESSAGE},
        headers=registered_user["headers"],
    )

    assert response.status_code == 200, response.text
    assert PLANNER in provider.calls and len(provider.calls) >= 2
    await _recorded(registered_user["user_id"], provider, rows=len(provider.calls))


async def test_a_request_failing_after_its_llm_calls_is_recorded(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The planner and the agent ran, then the output review raised."""

    async def failing_review(self, *args, **kwargs):
        raise RuntimeError("guardrail review failed")

    monkeypatch.setattr(OutputGuardrailService, "review", failing_review)

    # Unhandled, so the test client re-raises it (a 500 to a real client).
    with pytest.raises(RuntimeError, match="guardrail review failed"):
        await e2e_client.post(
            "/api/v1/chat",
            data={"conversation_id": conversation_id, "message": MESSAGE},
            headers=registered_user["headers"],
        )

    assert PLANNER in provider.calls and len(provider.calls) >= 2
    await _recorded(registered_user["user_id"], provider, rows=len(provider.calls))


async def test_a_quota_refusal_is_recorded_once(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """413; the planner's call is recorded, the refused agent call was never made."""

    monkeypatch.setattr(get_settings().rate_limit, "TOKEN_QUOTA_PER_REQUEST", 50_000)
    # The planner's call leaves 10 tokens, so the agent's call is refused.
    provider.planner_usage = LLMTokenUsageDTO(
        prompt_tokens=49_000, completion_tokens=990, total_tokens=49_990
    )

    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": MESSAGE},
        headers=registered_user["headers"],
    )

    assert response.status_code == 413, response.text
    assert provider.calls == [PLANNER]
    await _recorded(registered_user["user_id"], provider, rows=1)


async def test_a_stream_the_client_abandons_is_recorded(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
) -> None:
    """
    The client goes away while the agent's call is in flight: the request
    is cancelled; the planner's tokens were spent and are recorded.
    """

    provider.hold_agent = asyncio.Event()

    async def consume() -> None:
        async with e2e_client.stream(
            "POST",
            "/api/v1/chat/stream",
            data={"conversation_id": conversation_id, "message": MESSAGE},
            headers=registered_user["headers"],
        ) as response:
            await response.aread()

    client = asyncio.create_task(consume())
    # Retrieval runs first with the real reranker, loaded on first use: about
    # 20 s on a CPU host, so 10 s timed out before the agent's call.
    await asyncio.wait_for(provider.agent_waiting.wait(), timeout=60)
    client.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await client

    assert provider.calls == [PLANNER]
    # The planner's call, and the cancelled agent call as an error with no tokens.
    await _recorded(registered_user["user_id"], provider, rows=2)
    statuses = sorted(row.status for row in await call_rows(registered_user["user_id"]))
    assert statuses == ["error", "ok"]
