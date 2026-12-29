"""
E2E: chat.turn_lifecycle on (messages-design §4.1-4.3, MSG-1/3/5), over
real HTTP and Postgres with the MSG-1 columns. These were deferred from
the lifecycle commit until the migration existed.

- A streamed turn ends `complete`, with RESPONSE_RETURNED for its message.
- A client that leaves before the answer is saved leaves the turn
  `cancelled` / CLIENT_DISCONNECTED; the USER message (commit #1) stays.
- A client that leaves after the answer is saved leaves it `complete`.
- A request refused by the per-request token quota leaves the turn
  `failed` with REQUEST_TOKEN_QUOTA_EXCEEDED, listed in the history.
- An answer resumed after an approval stores its citations and writes
  RESPONSE_RETURNED (MSG-5).
- An answer over 10,000 characters is saved whole (content is text).

LLM calls are stubbed as in the other e2e tests; everything else is real.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, func, select

import core.runtime_config as runtime_config_module
from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.openai_compatible import OpenAICompatibleClient
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.compliance_log import (
    ComplianceLogRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.base import BaseAgent
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.planning.llm_planner import LLMPlanGenerator
from application.services.chat import ChatService
from config.settings import get_settings
from core.constants import ERROR_CLIENT_DISCONNECTED, ERROR_REQUEST_TOKEN_QUOTA_EXCEEDED
from core.dto.clients.llm import LLMResponseDTO, LLMTokenUsageDTO
from core.enums import ComplianceEventTypeEnum, MessageRoleEnum, MessageStatusEnum
from main import app as fastapi_app
from tests.e2e.hitl_helpers import (
    approve_then_final_script,
    legal_agent_may_send,
    scripted_boundaries,
    start_pending_send,
)
from tests.e2e.test_chat_stream import CHAT_MESSAGE, FINAL_ANSWER, _plan, _sse_events
from tests.e2e.test_request_token_quota import PLAN

# Captured at import, before the hermetic_llm fixture replaces it.
REAL_GENERATE = LLMClient.generate


@pytest.fixture
def turn_lifecycle(e2e_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """chat.turn_lifecycle on for this test: the orchestrator's pinned turn
    config and the config ChatService and HitlResumeService read outside it."""

    orchestrator = fastapi_app.state.ai_orchestrator
    snapshot = orchestrator._runtime_config

    async def pinned():
        return dataclasses.replace(await snapshot(), chat_turn_lifecycle=True)

    monkeypatch.setattr(orchestrator, "_runtime_config", pinned)

    provider = runtime_config_module._provider

    def ambient():
        base = provider() if provider is not None else runtime_config_module.RuntimeConfig()
        return dataclasses.replace(base, chat_turn_lifecycle=True)

    monkeypatch.setattr(runtime_config_module, "_provider", ambient)


async def _messages(conversation_id: str) -> list[Message]:
    async with session_factory() as session:
        result = await session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        )
        return list(result.scalars())


async def _response_returned(user_id: str, since: datetime) -> list:
    async with session_factory() as session:
        return await ComplianceLogRepository(session=session).list_for_user(
            user_id=user_id,
            start=since - timedelta(seconds=5),
            end=datetime.now(UTC) + timedelta(seconds=5),
            event_type=ComplianceEventTypeEnum.RESPONSE_RETURNED,
        )


def _answering(answer: str, *, hold: asyncio.Event | None = None, reached=None):
    """Patches for the planner and agent LLM calls; optionally hold the agent."""

    decision = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        reason="Answering.",
        final_response=answer,
    )

    async def fake_reason(self, *, request, context=()):
        if hold is not None:
            reached.set()
            await hold.wait()
        return decision

    async def fake_plan_generate(self, *, request):
        return _plan(message=CHAT_MESSAGE)

    stack = AsyncExitStack()
    stack.enter_context(patch.object(LLMPlanGenerator, "generate", fake_plan_generate))
    stack.enter_context(patch.object(BaseAgent, "_reason", fake_reason))
    return stack


async def _abandon_stream(
    client: AsyncClient,
    *,
    user: dict,
    conversation_id: str,
    once: asyncio.Event,
) -> None:
    """Start /chat/stream, then cancel the client as soon as ``once`` is set."""

    async def consume() -> None:
        async with client.stream(
            "POST",
            "/api/v1/chat/stream",
            data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
            headers=user["headers"],
        ) as response:
            await response.aread()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(once.wait(), timeout=60)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _wait_for_status(conversation_id: str, status: str) -> list[Message]:
    """The cancelled turn is marked on its own shielded session; wait for it."""

    for _ in range(50):
        messages = await _messages(conversation_id)
        if any(m.role == MessageRoleEnum.ASSISTANT and m.status == status for m in messages):
            return messages
        await asyncio.sleep(0.1)
    return await _messages(conversation_id)


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_a_streamed_turn_ends_complete_with_response_returned(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    turn_lifecycle: None,
) -> None:
    started = datetime.now(UTC)

    async with _answering(FINAL_ANSWER):
        async with e2e_client.stream(
            "POST",
            "/api/v1/chat/stream",
            data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
            headers=registered_user["headers"],
        ) as response:
            assert response.status_code == 200
            events = _sse_events((await response.aread()).decode("utf-8"))

    assert events[-1][0] == "complete"
    user, assistant = await _messages(conversation_id)
    assert (user.role, user.status) == (MessageRoleEnum.USER, "complete")
    assert (assistant.status, assistant.error_code) == ("complete", None)
    assert assistant.content == FINAL_ANSWER
    assert events[-1][1]["metadata"]["assistant_message_id"] == assistant.id

    returned = await _response_returned(registered_user["user_id"], started)
    assert [row.message_id for row in returned] == [assistant.id]


@pytest.mark.asyncio
async def test_a_client_that_leaves_before_the_answer_is_saved_cancels_the_turn(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    turn_lifecycle: None,
) -> None:
    hold, reached = asyncio.Event(), asyncio.Event()

    async with _answering(FINAL_ANSWER, hold=hold, reached=reached):
        await _abandon_stream(
            e2e_client, user=registered_user, conversation_id=conversation_id, once=reached
        )

    messages = await _wait_for_status(conversation_id, MessageStatusEnum.CANCELLED.value)
    user, assistant = messages
    # Commit #1 stands: the user said it.
    assert (user.role, user.status, user.content) == (
        MessageRoleEnum.USER,
        "complete",
        CHAT_MESSAGE,
    )
    assert assistant.role == MessageRoleEnum.ASSISTANT
    assert (assistant.status, assistant.error_code) == (
        "cancelled",
        ERROR_CLIENT_DISCONNECTED,
    )
    assert assistant.content == ""


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_a_client_that_leaves_after_the_answer_is_saved_keeps_it_complete(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    turn_lifecycle: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = asyncio.Event()
    finalize = ChatService._finalize_turn

    async def finalize_then_stall(self, **kwargs):
        message = await finalize(self, **kwargs)
        saved.set()
        # The client leaves while the saved answer is still being streamed.
        await asyncio.Event().wait()
        return message

    monkeypatch.setattr(ChatService, "_finalize_turn", finalize_then_stall)

    async with _answering(FINAL_ANSWER):
        await _abandon_stream(
            e2e_client, user=registered_user, conversation_id=conversation_id, once=saved
        )

    await asyncio.sleep(0.5)  # a wrong mark_failed would land in this window
    user, assistant = await _messages(conversation_id)
    assert (assistant.status, assistant.error_code) == ("complete", None)
    assert assistant.content == FINAL_ANSWER


@pytest.mark.asyncio
async def test_a_quota_refusal_leaves_a_failed_turn_in_the_history(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    turn_lifecycle: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The planner's call leaves 10 tokens; the agent's call is refused (413)."""

    quota = 50_000
    monkeypatch.setattr(get_settings().rate_limit, "TOKEN_QUOTA_PER_REQUEST", quota)

    async def _generate(self, *, request):
        schema = (request.response_format or {}).get("json_schema", {}).get("name")
        if schema == "ExecutionPlanResponseSchema":
            content = PLAN
            usage = LLMTokenUsageDTO(
                prompt_tokens=49_000, completion_tokens=990, total_tokens=quota - 10
            )
        else:
            content = {"decision_type": "final", "final_response": FINAL_ANSWER}
            usage = LLMTokenUsageDTO(prompt_tokens=700, completion_tokens=100, total_tokens=800)
        return LLMResponseDTO(
            content=json.dumps(content), provider=self.provider, model=self.model, usage=usage
        )

    monkeypatch.setattr(LLMClient, "generate", REAL_GENERATE)
    monkeypatch.setattr(OpenAICompatibleClient, "_generate", _generate)
    monkeypatch.setattr(LocalLLMClient, "_generate", _generate)

    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
        headers=registered_user["headers"],
    )

    assert response.status_code == 413, response.text
    assert response.json()["error"]["code"] == ERROR_REQUEST_TOKEN_QUOTA_EXCEEDED

    user, assistant = await _messages(conversation_id)
    assert (user.status, user.content) == ("complete", CHAT_MESSAGE)
    assert (assistant.status, assistant.error_code, assistant.content) == (
        "failed",
        ERROR_REQUEST_TOKEN_QUOTA_EXCEEDED,
        "",
    )

    history = await e2e_client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=registered_user["headers"],
    )
    assert history.status_code == 200, history.text
    items = history.json()["data"]["items"]
    assert [(item["role"], item["status"]) for item in items] == [
        ("user", "complete"),
        ("assistant", "failed"),
    ]
    assert items[1]["error_code"] == ERROR_REQUEST_TOKEN_QUOTA_EXCEEDED
    assert "error_code" not in items[0]


@pytest_asyncio.fixture
async def legal_agent_send_policy() -> AsyncIterator[None]:
    async with legal_agent_may_send():
        yield


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_an_answer_resumed_after_approval_stores_citations_and_response_returned(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    legal_agent_send_policy: None,
    turn_lifecycle: None,
) -> None:
    mcp_calls: list[dict[str, Any]] = []
    started = datetime.now(UTC)

    with scripted_boundaries(approve_then_final_script(), mcp_calls):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approve = await e2e_client.post(
            f"/api/v1/approvals/{approval['approval_id']}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )
        assert approve.status_code == 200, approve.text
        assert approve.json()["data"]["resume_status"] == "completed"

    resumed = [
        m
        for m in await _messages(conversation_id)
        if (m.message_metadata or {}).get("resumed_agent_action_id")
    ]
    assert len(resumed) == 1
    (answer,) = resumed
    assert answer.status == "complete"
    assert answer.citations is not None, "MSG-5: the resumed answer's citations are stored"
    assert answer.citations["citations"] or answer.citations["sources"]

    returned = await _response_returned(registered_user["user_id"], started)
    assert answer.id in [row.message_id for row in returned]


# On the question's subject: the gate replaces an irrelevant answer, cut off or not.
CUT_OFF_ANSWER = (
    "Section 2(1)(ta) of the IT Act 2000 defines 'electronic signature' "
    "as authentication of an electronic record by a subscriber using the"
)


@pytest.mark.requires_rag
@pytest.mark.parametrize("path", ["chat", "chat/stream"])
@pytest.mark.parametrize("lifecycle", [True, False])
@pytest.mark.asyncio
async def test_an_answer_cut_off_twice_is_saved_and_listed_as_incomplete(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    request: pytest.FixtureRequest,
    path: str,
    lifecycle: bool,
) -> None:
    if lifecycle:
        request.getfixturevalue("turn_lifecycle")
    rewrites = []

    async def cut_off_again(self, **kwargs):
        rewrites.append(kwargs["unfinished"].text)
        return CUT_OFF_ANSWER

    async with _answering(CUT_OFF_ANSWER):
        with patch.object(BaseAgent, "write_answer", cut_off_again):
            response = await e2e_client.post(
                f"/api/v1/{path}",
                data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
                headers=registered_user["headers"],
            )

    assert response.status_code == 200, response.text
    if path == "chat":
        sent = response.json()["data"]["assistant_message"]["metadata"]
    else:
        sent = _sse_events(response.text)[-1][1]["metadata"]["response_metadata"]
    assert sent["completeness"] == "incomplete"
    assert sent.get("groundedness") is None
    assert rewrites == [CUT_OFF_ANSWER]

    _user, assistant = await _messages(conversation_id)
    assert (assistant.status, assistant.content) == ("incomplete", CUT_OFF_ANSWER)
    listed = await e2e_client.get(
        f"/api/v1/conversations/{conversation_id}/messages", headers=registered_user["headers"]
    )
    item = listed.json()["data"]["items"][-1]
    assert (item["status"], item["metadata"]["completeness"]) == ("incomplete", "incomplete")


@pytest_asyncio.fixture
async def long_answer_cleanup(conversation_id: str) -> AsyncIterator[None]:
    """
    Delete the over-10,000-character answer this test saves, in this
    test's own conversation only: left behind, it makes the test database
    refuse `alembic downgrade` past 75e5a91681de (content back to
    varchar(10000)).
    """

    yield
    async with session_factory() as session:
        await session.execute(
            delete(Message).where(
                Message.conversation_id == conversation_id,
                Message.role == MessageRoleEnum.ASSISTANT,
                func.char_length(Message.content) > 10_000,
            )
        )
        await session.commit()


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_an_answer_over_10000_characters_is_saved_whole(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    turn_lifecycle: None,
    long_answer_cleanup: None,
) -> None:
    long_answer = (FINAL_ANSWER + " ") * (12_000 // len(FINAL_ANSWER) + 1)
    long_answer = long_answer[:12_000].rstrip()
    assert len(long_answer) > 10_000

    async with _answering(long_answer):
        response = await e2e_client.post(
            "/api/v1/chat",
            data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
            headers=registered_user["headers"],
        )

    assert response.status_code == 200, response.text
    _user, assistant = await _messages(conversation_id)
    assert assistant.status == "complete"
    assert assistant.content == response.json()["data"]["assistant_message"]["content"]
    assert len(assistant.content) > 10_000
