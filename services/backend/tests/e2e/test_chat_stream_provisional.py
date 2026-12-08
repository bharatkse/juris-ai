"""
/chat/stream with chat.provisional_stream on, over real HTTP, Postgres and
the real Presidio PII detector (LLM calls stubbed as in test_chat_stream.py).

- The PII-redacted draft streams before the final checks; when the checks
  agree, no correction follows and the persisted text is the draft.
- When the answer gate replaces the draft, one `correction` carries the
  persisted text.
- The `complete` event carries the persisted event ids either way.
"""

from __future__ import annotations

import dataclasses
from contextlib import AsyncExitStack
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from adapters.persistence.sqlalchemy.repositories.conversation_event import (
    ConversationEventRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.base import BaseAgent
from agentic.agents.runtime.continuation import UNVERIFIED_ANSWER_MESSAGE
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.planning.llm_planner import LLMPlanGenerator
from core.enums import MessageRoleEnum
from main import app as fastapi_app
from tests.e2e.test_chat_stream import (
    CHAT_MESSAGE,
    FINAL_ANSWER,
    PII_MESSAGE,
    RAW_PII_ANSWER,
    _plan,
    _sse_events,
)


@pytest.fixture
def provisional_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn chat.provisional_stream on for this test's turns only."""

    orchestrator = fastapi_app.state.ai_orchestrator
    snapshot = orchestrator._runtime_config

    async def provisional_snapshot():
        return dataclasses.replace(await snapshot(), chat_provisional_stream=True)

    monkeypatch.setattr(orchestrator, "_runtime_config", provisional_snapshot)


async def _stream(
    client: AsyncClient,
    *,
    user: dict,
    conversation_id: str,
    message: str,
    answer: str,
) -> tuple[str, list[tuple[str | None, dict]]]:
    decision = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        reason="Answering.",
        final_response=answer,
    )

    async def fake_reason(self, *, request, context=()):
        return decision

    async def fake_plan_generate(self, *, request):
        return _plan(message=message)

    async with AsyncExitStack() as patches:
        patches.enter_context(patch.object(LLMPlanGenerator, "generate", fake_plan_generate))
        patches.enter_context(patch.object(BaseAgent, "_reason", fake_reason))
        async with client.stream(
            "POST",
            "/api/v1/chat/stream",
            data={"conversation_id": conversation_id, "message": message},
            headers=user["headers"],
        ) as response:
            assert response.status_code == 200
            raw = (await response.aread()).decode("utf-8")

    return raw, _sse_events(raw)


async def _assistant_event(conversation_id: str):
    async with session_factory() as session:
        events = await ConversationEventRepository(session=session).list(
            conversation_id=conversation_id,
        )
    (assistant,) = (e for e in events if e.role == MessageRoleEnum.ASSISTANT)
    return assistant


@pytest.mark.asyncio
async def test_the_redacted_draft_streams_first_and_stands_when_the_checks_agree(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    hermetic_llm,
    provisional_stream,
) -> None:
    raw, events = await _stream(
        e2e_client,
        user=registered_user,
        conversation_id=conversation_id,
        message=PII_MESSAGE,
        answer=RAW_PII_ANSWER,
    )

    names = [name for name, _ in events]
    statuses = [data["metadata"].get("status") for _, data in events]
    assert names[-1] == "complete"
    assert "correction" not in names
    assert statuses[0] == "working"
    assert events[0][1]["metadata"]["phase"] == "planning"
    assert statuses.count("provisional") == 1
    assert statuses.index("provisional") < statuses.index("complete")

    draft = events[statuses.index("provisional")][1]["content"]
    assert "[REDACTED" in draft
    assert "ABCDE1234F" not in raw

    assistant = await _assistant_event(conversation_id)
    assert assistant.content == draft

    complete = events[-1][1]
    assert complete["content"] == ""
    assert complete["metadata"]["assistant_event_id"] == str(assistant.id)
    assert complete["metadata"]["conversation_id"] == conversation_id


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_a_draft_the_answer_gate_replaces_is_corrected_to_the_persisted_text(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    hermetic_llm,
    provisional_stream,
) -> None:
    hermetic_llm.groundedness_provider_down = True

    _raw, events = await _stream(
        e2e_client,
        user=registered_user,
        conversation_id=conversation_id,
        message=CHAT_MESSAGE,
        answer=FINAL_ANSWER,
    )

    names = [name for name, _ in events]
    assert names[-2:] == ["correction", "complete"]
    provisional = [d for _, d in events if d["metadata"].get("status") == "provisional"]
    assert [d["content"] for d in provisional] == [FINAL_ANSWER]

    correction = events[-2][1]
    assert correction["metadata"] == {
        "status": "corrected",
        "mode": "snapshot",
        "reason": "answer_replaced",
    }
    assert correction["content"] == UNVERIFIED_ANSWER_MESSAGE

    assistant = await _assistant_event(conversation_id)
    assert assistant.content == correction["content"]
