"""
E2E: one chat turn is bounded by turn.deadline_s (runtime settings), end to
end, on /chat/stream.

- A local planner that never answers doesn't cost the turn its answer: the
  local call stops early enough (turn.answer_reserve_s) for the failover
  plan and the answer, which streams before the stream closes, inside the
  deadline.
- A turn that still runs out of time ends with a typed EXECUTION_TIMEOUT
  error event, never an empty body or a generic EXECUTION_ERROR.
- An agent that runs out of its own time budget ends the turn
  partial_timeout: the user gets the fixed "ran out of time" reply, never a
  draft passed off as a full answer, and the message is stored and listed
  with answered=false (what the web's "Incomplete answer" notice reads).

FAKE PROVIDERS (tests only): the planner's model calls are stubbed one level
down (LocalLLMClient._generate, OpenAICompatibleClient._generate) and the agent's
reasoning at BaseAgent._reason, so the real orchestrator, planner, executor,
stream route and persistence run against the real database.
"""

from __future__ import annotations

import asyncio
import dataclasses
import time

import pytest
from httpx import AsyncClient

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.openai_compatible import OpenAICompatibleClient
from agentic.agents.base import BaseAgent
from agentic.agents.runtime.lifecycle.budget import AgentExecutionBudget
from agentic.agents.runtime.lifecycle.termination import TURN_TIMED_OUT_MESSAGE
from core.constants import ERROR_EXECUTION_TIMEOUT
from core.dto.clients.llm import LLMResponseDTO
from core.enums import AgentTypeEnum, ExecutionModeEnum, IntentEnum
from core.exceptions.client import ClientConnectionError, ClientTimeoutError
from core.models.planning import ExecutionPlanResponseSchema, ExecutionStepResponseSchema
from main import app as fastapi_app
from tests.e2e.hitl_helpers import FINAL_ANSWER, final_decision

pytestmark = pytest.mark.requires_remote_routing

REAL_GENERATE = LLMClient.generate
TURN_DEADLINE = 8.0
ANSWER_RESERVE = 4.0
# No template matches this, so the LLM planner runs.
MESSAGE = "Summarise my situation."


async def _hang(*_args, **_kwargs):
    await asyncio.Event().wait()


def _plan_json() -> str:
    return ExecutionPlanResponseSchema(
        intent=IntentEnum.GENERAL,
        mode=ExecutionModeEnum.SEQUENTIAL,
        steps=(
            ExecutionStepResponseSchema(
                id="step-1",
                agent=AgentTypeEnum.LEGAL,
                instruction=MESSAGE,
                depends_on=(),
                stage=1,
                arguments={},
            ),
        ),
        metadata={},
    ).model_dump_json()


@pytest.fixture
async def short_turn(e2e_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    turn.deadline_s / turn.answer_reserve_s shortened for this app, through
    the per-turn snapshot the orchestrator pins (what an admin's settings
    change does). The planner's minimum failover time is shortened to fit.

    The RAG models are loaded first, as the app's startup warm-up does
    before traffic: a cold load in a worker thread holds the GIL and
    stalls the event loop for seconds, which would time the model load,
    not the turn.
    """

    await fastapi_app.state.rag_runtime.warm_up()

    orchestrator = fastapi_app.state.ai_orchestrator
    snapshot = orchestrator._runtime_config

    async def short_snapshot():
        config = await snapshot()
        return dataclasses.replace(
            config, turn_deadline_s=TURN_DEADLINE, turn_answer_reserve_s=ANSWER_RESERVE
        )

    monkeypatch.setattr(orchestrator, "_runtime_config", short_snapshot)
    monkeypatch.setattr(orchestrator._planner._llm_planner, "_min_fallback_seconds", 1.0)
    monkeypatch.setattr(LLMClient, "generate", REAL_GENERATE)


@pytest.fixture
def groq_plans_fast(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fake Groq: answers the planner at once; any other call is 'down'."""

    calls: list[str] = []

    async def groq(self, *, request):
        if "ExecutionPlanResponseSchema" not in str(request.response_format):
            raise ClientConnectionError()  # judges fail open
        calls.append("plan")
        return LLMResponseDTO(content=_plan_json(), provider="groq", model="fake")

    monkeypatch.setattr(OpenAICompatibleClient, "_generate", groq)
    return calls


async def _stream(e2e_client: AsyncClient, headers: dict, conversation_id: str):
    """(seconds since the request, event name) per event, and the body."""

    events: list[tuple[float, str]] = []
    body = ""
    started = time.monotonic()
    async with e2e_client.stream(
        "POST",
        "/api/v1/chat/stream",
        data={"conversation_id": conversation_id, "message": MESSAGE},
        headers=headers,
    ) as response:
        assert response.status_code == 200
        async for chunk in response.aiter_text():
            body += chunk
            for line in chunk.splitlines():
                if line.startswith("event:"):
                    events.append((time.monotonic() - started, line[6:].strip()))
    return events, body, time.monotonic() - started


async def test_a_hung_local_planner_still_answers_within_the_turn_deadline(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    short_turn: None,
    groq_plans_fast: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def reason(self, *, request, context=()):
        return final_decision()

    monkeypatch.setattr(LocalLLMClient, "_generate", _hang)
    monkeypatch.setattr(BaseAgent, "_reason", reason)

    events, body, elapsed = await _stream(e2e_client, registered_user["headers"], conversation_id)

    assert elapsed < TURN_DEADLINE, f"turn took {elapsed:.1f}s"
    assert groq_plans_fast == ["plan"]
    names = [name for _, name in events]
    assert "error" not in names, body
    assert names[-1] == "complete"
    # The answer's text is streamed before the stream closes.
    first_content = next(at for at, name in events if name == "message")
    assert first_content <= events[-1][0]
    assert FINAL_ANSWER.split()[0] in body


async def test_a_turn_out_of_time_ends_with_a_typed_timeout_event(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    short_turn: None,
    groq_plans_fast: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(LocalLLMClient, "_generate", _hang)
    monkeypatch.setattr(BaseAgent, "_reason", _hang)

    events, body, elapsed = await _stream(e2e_client, registered_user["headers"], conversation_id)

    assert elapsed < TURN_DEADLINE + 2, f"turn took {elapsed:.1f}s"
    names = [name for _, name in events]
    # Progress events while it runs (JA-125), then exactly one error, last:
    # never a dropped connection.
    assert names[0] == "progress"
    assert [name for name in names if name != "progress"] == ["error"]
    assert names[-1] == "error"
    assert ERROR_EXECUTION_TIMEOUT in body
    assert "ran out of time" in body


async def test_an_agent_out_of_time_ends_the_turn_partial_timeout(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    short_turn: None,
    groq_plans_fast: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A slow agent: its reasoning call outlasts the agent's 1 s budget and is
    cut off, so the agent ends partial_timeout while the turn still has
    time to finish and reply.
    """

    graph_factory = fastapi_app.state.ai_orchestrator._executor._graph_factory
    monkeypatch.setattr(
        graph_factory,
        "_agent_budget",
        lambda: AgentExecutionBudget(max_execution_time_seconds=1.0),
    )

    async def slow(self, *, request, context=()):
        await asyncio.sleep(1.5)
        raise ClientTimeoutError()

    monkeypatch.setattr(LocalLLMClient, "_generate", _hang)
    monkeypatch.setattr(BaseAgent, "_reason", slow)

    events, body, elapsed = await _stream(e2e_client, registered_user["headers"], conversation_id)

    assert elapsed < TURN_DEADLINE, f"turn took {elapsed:.1f}s"
    names = [name for _, name in events]
    assert "error" not in names, body
    assert names[-1] == "complete"
    assert "ran out of time" in body

    listed = await e2e_client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=registered_user["headers"],
    )
    assert listed.status_code == 200, listed.text
    assistant = [item for item in listed.json()["data"]["items"] if item["role"] == "assistant"]
    assert len(assistant) == 1
    assert assistant[0]["content"] == TURN_TIMED_OUT_MESSAGE
    assert assistant[0]["metadata"]["termination_reason"] == "partial_timeout"
    assert assistant[0]["metadata"]["answered"] is False
