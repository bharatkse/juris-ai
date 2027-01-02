"""
E2E: deleting a conversation in every state a run or an approval can be in,
through the real API and database. Only the LLM and the MCP hop are scripted
(hitl_helpers.py). The app's own background cleanup runs, limited to this
test's conversations and off until the test confirms it (Scope.confirm_app).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select, text, update

import main
from adapters.clients.llm.base import LLMClient
from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.base import BaseAgent
from agentic.planning.llm_planner import LLMPlanGenerator
from application.services import conversation_deletion
from application.services.approval_state import ApprovalTimeLimits, approval_state
from application.services.chat import ChatService
from application.services.conversation_summarization import ConversationSummarizationService
from core.enums import AgentActionStatusEnum, MessageRoleEnum
from main import app as fastapi_app
from tests.e2e.conftest import LLMStub, _llm_client_classes
from tests.e2e.deletion_helpers import (
    Scope,
    delete_conversation,
    has_state,
    message_count,
    new_conversation,
    pass_time_limit,
    runs_of,
    saved_state,
    scoped,
    someone_waits_for_a_lock,
    write_late,
)
from tests.e2e.hitl_helpers import (
    CHAT_MESSAGE,
    DRAFT,
    approve_then_final_script,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    start_pending_send,
)
from tests.e2e.test_chat_stream import _sse_events
from tests.e2e.test_chat_turn_lifecycle import turn_lifecycle  # noqa: F401 -- a fixture
from tests.e2e.test_hitl_resume_concurrency import (
    commit_decision_only,
    fetch_action,
    set_action,
)


@pytest_asyncio.fixture
async def scope(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Scope]:
    async with scoped() as scope:
        monkeypatch.setattr(main, "create_agent_state_cleanup", scope.app_cleanup)
        yield scope


@pytest.fixture
def mcp_calls() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def script() -> list[Any]:
    return approve_then_final_script()


@pytest_asyncio.fixture
async def chat(
    scope: Scope,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    mcp_calls: list,
    script: list,
) -> AsyncIterator[str]:
    """The conversation's ID, with the LLM and the MCP hop scripted."""

    # On an empty database the app's startup has confirmed it already.
    await scope.unconfirm()
    scope.ids.add(conversation_id)
    async with legal_agent_may_send():
        with scripted_boundaries(script, mcp_calls):
            yield conversation_id


async def _approval(approval_id: str) -> tuple[str, str | None, bool]:
    """Its status, send outcome and can_retry, as the API derives them."""

    async with session_factory() as session:
        approval = await ApprovalRepository(session=session).get(approval_id)
        assert approval is not None
        state = approval_state(
            status=approval.status,
            decision_type=approval.decision_type,
            decided_at=approval.decided_at,
            action=await session.get(AgentAction, approval.agent_action_id),
            limits=ApprovalTimeLimits.at(datetime.now(UTC)),
        )
    outcome = state.send_outcome
    return state.status.value, outcome.value if outcome else None, state.can_retry


async def _decide(client: AsyncClient, approval_id: str, user: dict):
    return await client.post(
        f"/api/v1/approvals/{approval_id}", json={"decision": "approve"}, headers=user["headers"]
    )


async def _resume(client: AsyncClient, approval_id: str, user: dict):
    return await client.post(f"/api/v1/approvals/{approval_id}/resume", headers=user["headers"])


async def _eventually(check: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(15):
        while not await check():
            await asyncio.sleep(0.05)


class _Held:
    """Stops a patched coroutine until released."""

    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.release = asyncio.Event()

    async def wait(self) -> None:
        self.reached.set()
        await self.release.wait()


@pytest.fixture
def held_agent(chat: str) -> Iterator[_Held]:
    """
    The agent's LLM call hangs until released. Undone before ``chat``'s own patch
    of the same method: monkeypatch is undone after it, and would put the
    scripted method back for every later test.
    """

    held, scripted = _Held(), BaseAgent._reason

    async def reason(self, *, request, context=()):
        await held.wait()
        return await scripted(self, request=request, context=context)

    with patch.object(BaseAgent, "_reason", reason):
        yield held


def _start_turn(client: AsyncClient, user: dict, conversation_id: str, path: str = "/api/v1/chat"):
    return asyncio.create_task(
        client.post(
            path,
            data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
            headers=user["headers"],
        )
    )


@pytest.mark.asyncio
async def test_a_waiting_approval_is_cancelled_for_good_and_the_state_goes(
    scope: Scope, chat: str, e2e_client: AsyncClient, registered_user: dict, mcp_calls: list
) -> None:
    approval_id = (
        await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    )["approval_id"]
    (run,) = await runs_of(chat)
    assert run.ended_at is not None  # paused, so nothing is writing
    assert await has_state(run.thread_id)
    await scope.confirm_app()

    response = await delete_conversation(e2e_client, chat, registered_user)

    assert (response.status_code, response.content) == (204, b"")
    shown = await _approval(approval_id)
    assert shown == ("cancelled", None, False)
    assert (await fetch_action(approval_id)).status is AgentActionStatusEnum.EXPIRED

    # The delete itself woke the app's cleanup, 10 minutes before its next turn.
    async def gone() -> bool:
        return not await has_state(run.thread_id)

    await _eventually(gone)
    assert (await runs_of(chat))[0].state_deleted_at is not None  # until the second check

    # Brought back by hand, it stays cancelled and nothing is ever sent.
    async with session_factory() as session:
        await session.execute(
            update(Conversation).where(Conversation.id == chat).values(deleted_at=None)
        )
        await session.commit()
    assert (await _decide(e2e_client, approval_id, registered_user)).status_code == 409
    assert (await _resume(e2e_client, approval_id, registered_user)).status_code == 409
    assert (await _approval(approval_id))[0] == "cancelled"
    assert mcp_calls == []


@pytest.mark.asyncio
async def test_the_saved_decision_goes_with_the_chat(
    scope: Scope, chat: str, e2e_client: AsyncClient, registered_user: dict
) -> None:
    """It holds the drafted message: its recipient and its text."""

    await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    (run,) = await runs_of(chat)
    saved = await saved_state(run.thread_id)
    assert all(value.encode() in saved for value in DRAFT.values())
    await scope.confirm_app()

    await delete_conversation(e2e_client, chat, registered_user)

    async def gone() -> bool:
        return not await has_state(run.thread_id)

    await _eventually(gone)
    assert await saved_state(run.thread_id) == b""


@pytest.mark.asyncio
async def test_an_approved_unsent_message_can_no_longer_be_sent(
    chat: str, e2e_client: AsyncClient, registered_user: dict, mcp_calls: list
) -> None:
    approval_id = (
        await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    )["approval_id"]
    await commit_decision_only(approval_id, registered_user["user_id"])

    response = await delete_conversation(e2e_client, chat, registered_user)

    assert response.status_code == 204
    shown = await _approval(approval_id)
    assert shown == (
        "cancelled",
        "not_sent",
        False,
    )
    assert (await _resume(e2e_client, approval_id, registered_user)).status_code == 409
    assert mcp_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/v1/chat", "/api/v1/chat/stream"])
async def test_a_running_turn_is_stopped_and_saves_nothing(
    scope: Scope,
    chat: str,
    held_agent: _Held,
    e2e_client: AsyncClient,
    registered_user: dict,
    path: str,
) -> None:
    turn = _start_turn(e2e_client, registered_user, chat, path)
    await asyncio.wait_for(held_agent.reached.wait(), 30)
    (run,) = await runs_of(chat)
    assert run.ended_at is None and run.active_until > datetime.now(UTC)
    await scope.confirm_app()

    # Not blocked by the turn, whose LLM call never returns.
    response = await asyncio.wait_for(delete_conversation(e2e_client, chat, registered_user), 5)
    assert response.status_code == 204
    answer = await asyncio.wait_for(turn, 10)

    if path.endswith("stream"):
        event, data = _sse_events(answer.text)[-1]
        assert (event, data["code"]) == ("error", "CONVERSATION_DELETED"), answer.text
    else:
        assert answer.status_code == 409, answer.text
        assert answer.json()["error"]["code"] == "CONVERSATION_DELETED"
    assert await message_count(chat) == 0

    async def gone() -> bool:
        return not await has_state(run.thread_id)

    await _eventually(gone)


@pytest.mark.asyncio
@pytest.mark.usefixtures("turn_lifecycle")
async def test_a_running_turn_is_stopped_with_the_turn_lifecycle_on(
    chat: str,
    held_agent: _Held,
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    """Its messages were saved when it started; the answer stays empty."""

    turn = _start_turn(e2e_client, registered_user, chat)
    await asyncio.wait_for(held_agent.reached.wait(), 30)

    await asyncio.wait_for(delete_conversation(e2e_client, chat, registered_user), 5)
    answer = await asyncio.wait_for(turn, 10)

    assert answer.json()["error"]["code"] == "CONVERSATION_DELETED"
    async with session_factory() as session:
        saved = await session.scalar(
            select(Message).where(
                Message.conversation_id == chat, Message.role == MessageRoleEnum.ASSISTANT
            )
        )
    assert saved is not None
    assert (saved.status, saved.error_code, saved.content) == (
        "failed",
        "CONVERSATION_DELETED",
        "",
    )


@pytest.mark.asyncio
async def test_a_run_in_another_process_is_stopped_by_the_database_notification(
    chat: str, held_agent: _Held, e2e_client: AsyncClient, registered_user: dict
) -> None:
    turn = _start_turn(e2e_client, registered_user, chat)
    await asyncio.wait_for(held_agent.reached.wait(), 30)

    # What another process's delete sends; this one's listener acts on it.
    async with session_factory() as session:
        await session.execute(text("select pg_notify('conversation_deleted', :id)"), {"id": chat})
        await session.commit()

    assert (await asyncio.wait_for(turn, 10)).json()["error"]["code"] == "CONVERSATION_DELETED"


@pytest.mark.asyncio
async def test_a_delete_nobody_hears_about_succeeds_and_cleanup_waits(
    scope: Scope,
    chat: str,
    held_agent: _Held,
    e2e_client: AsyncClient,
    registered_user: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    turn = _start_turn(e2e_client, registered_user, chat)
    await asyncio.wait_for(held_agent.reached.wait(), 30)
    (run,) = await runs_of(chat)
    await scope.confirm()

    def no_database() -> Any:
        raise ConnectionError("down")

    deletions = fastapi_app.state.conversation_deletions
    monkeypatch.setattr(deletions, "_session_factory", no_database)
    monkeypatch.setattr(deletions._runs, "cancel", lambda _id: 0)

    assert (await delete_conversation(e2e_client, chat, registered_user)).status_code == 204

    # Still running: left alone, however often cleanup looks.
    assert not await scope.cleanup().run()
    assert [r.thread_id for r in (await scope.cleanup().plan()).wait] == [run.thread_id]
    assert await has_state(run.thread_id)

    # Its answer and its new approval are thrown away.
    held_agent.release.set()
    answer = await asyncio.wait_for(turn, 30)
    assert answer.json()["error"]["code"] == "CONVERSATION_DELETED"
    assert await message_count(chat) == 0

    async def gone() -> bool:
        await scope.cleanup().run()
        return not await has_state(run.thread_id)

    await _eventually(gone)


@pytest.mark.asyncio
async def test_a_hung_notification_does_not_hold_the_delete(
    chat: str,
    e2e_client: AsyncClient,
    registered_user: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Hangs:
        async def __aenter__(self) -> None:
            await asyncio.sleep(3600)

        async def __aexit__(self, *_exc: object) -> None: ...

    monkeypatch.setattr(conversation_deletion, "_NOTIFY_TIMEOUT_S", 0.2)
    monkeypatch.setattr(fastapi_app.state.conversation_deletions, "_session_factory", Hangs)

    deleting = delete_conversation(e2e_client, chat, registered_user)
    assert (await asyncio.wait_for(deleting, 5)).status_code == 204


# As they are before scripted_boundaries() replaces them.
_REASON, _PLAN = BaseAgent._reason, LLMPlanGenerator.generate


@contextmanager
def model_calls() -> Iterator[list[str]]:
    """
    Every request to a model from here on, whoever makes it. The agent and the
    planner are the real ones again, so one that went on would show up here.
    """

    calls: list[str] = []

    async def generate(self: LLMClient, **_: Any) -> Any:
        calls.append("generate")
        raise RuntimeError("no model in this test")

    async def stream(self: LLMClient, **_: Any) -> Any:
        calls.append("stream")
        raise RuntimeError("no model in this test")
        yield

    with ExitStack() as patches:
        patches.enter_context(patch.object(BaseAgent, "_reason", _REASON))
        patches.enter_context(patch.object(LLMPlanGenerator, "generate", _PLAN))
        for client_class in _llm_client_classes():
            for name, fake in (("generate", generate), ("stream", stream)):
                if name in vars(client_class):
                    patches.enter_context(patch.object(client_class, name, fake))
        yield calls


def judge_calls(llm: LLMStub) -> tuple[int, ...]:
    return (llm.judge_calls, llm.groundedness_calls, llm.coverage_calls, llm.prompt_attack_calls)


@pytest.mark.asyncio
async def test_without_a_deletion_the_agent_does_ask_the_model_again(
    chat: str, e2e_client: AsyncClient, registered_user: dict, mcp_calls: list
) -> None:
    """The control for the next test: model_calls() sees an agent that goes on."""

    approval = await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    with model_calls() as asked:
        await _decide(e2e_client, approval["approval_id"], registered_user)
    assert len(mcp_calls) == 1
    assert asked


@pytest.mark.asyncio
async def test_a_message_being_sent_is_left_alone_and_the_agent_stops(
    hermetic_llm: LLMStub,
    scope: Scope,
    chat: str,
    script: list,
    e2e_client: AsyncClient,
    registered_user: dict,
    mcp_calls: list,
) -> None:
    approval_id = (
        await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    )["approval_id"]
    (run,) = await runs_of(chat)
    held, scripted_send = _Held(), MCPServerRegistry.call_tool

    async def slow_send(self, **kwargs):
        await held.wait()
        return await scripted_send(self, **kwargs)

    await scope.confirm()
    with patch.object(MCPServerRegistry, "call_tool", slow_send), model_calls() as asked:
        judged = judge_calls(hermetic_llm)
        approving = asyncio.create_task(_decide(e2e_client, approval_id, registered_user))
        await asyncio.wait_for(held.reached.wait(), 15)

        # The chat's lock isn't held during the send, so this doesn't wait.
        response = await asyncio.wait_for(delete_conversation(e2e_client, chat, registered_user), 5)
        assert response.status_code == 200
        assert response.json()["data"] == {
            "unconfirmed_sends": [
                {
                    "approval_id": approval_id,
                    "tool_name": "email_send",
                    "send_outcome": "sending",
                }
            ]
        }
        await scope.cleanup().run()
        assert await has_state(run.thread_id)

        held.release.set()
        decided = await asyncio.wait_for(approving, 15)
        # Nothing it left running asks a model either.
        await asyncio.sleep(0.5)
        assert asked == []
        assert judge_calls(hermetic_llm) == judged

    assert decided.status_code == 200, decided.text
    shown = await _approval(approval_id)
    assert shown[1:] == ("sent", False)
    assert len(mcp_calls) == 1
    # The agent didn't go on: its later decision was never asked for, and there
    # is no answer after the pending one.
    assert script == [final_decision()]
    assert await message_count(chat) == 2
    assert (await _resume(e2e_client, approval_id, registered_user)).status_code == 409

    async def gone() -> bool:
        await scope.cleanup().run()
        return not await has_state(run.thread_id)

    await _eventually(gone)
    assert len(mcp_calls) == 1


@pytest.mark.asyncio
async def test_a_message_with_an_unknown_outcome_is_reported_and_never_repeated(
    scope: Scope, chat: str, e2e_client: AsyncClient, registered_user: dict, mcp_calls: list
) -> None:
    approval_id = (
        await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    )["approval_id"]
    (run,) = await runs_of(chat)
    await commit_decision_only(approval_id, registered_user["user_id"])
    # Its process died during the send, an hour ago.
    await set_action(
        approval_id,
        status=AgentActionStatusEnum.EXECUTING,
        updated_at=datetime.now(UTC) - timedelta(hours=1),
    )

    response = await delete_conversation(e2e_client, chat, registered_user)

    assert response.status_code == 200
    (send,) = response.json()["data"]["unconfirmed_sends"]
    assert (send["approval_id"], send["send_outcome"]) == (approval_id, "unknown")

    await scope.confirm()
    assert await scope.cleanup().run() == {"deleted": 1}
    assert not await has_state(run.thread_id)
    # The action and its outcome stay.
    shown = await _approval(approval_id)
    assert shown == (
        "approved",
        "unknown",
        False,
    )
    assert (await _resume(e2e_client, approval_id, registered_user)).status_code == 409
    assert mcp_calls == []


@pytest.mark.asyncio
async def test_delete_and_approve_at_once_send_at_most_once_and_agree(
    chat: str, e2e_client: AsyncClient, registered_user: dict, mcp_calls: list
) -> None:
    approval_id = (
        await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    )["approval_id"]

    decided, _ = await asyncio.wait_for(
        asyncio.gather(
            _decide(e2e_client, approval_id, registered_user),
            delete_conversation(e2e_client, chat, registered_user),
        ),
        30,
    )

    shown = await _approval(approval_id)
    sent = shown[1] == "sent"
    assert len(mcp_calls) == (1 if sent else 0), (decided.text, shown)
    assert shown[2] is False
    if not sent:
        assert shown[0] == "cancelled"


@pytest.mark.asyncio
async def test_a_turn_saving_after_the_delete_started_saves_nothing(
    chat: str, held_agent: _Held, e2e_client: AsyncClient, registered_user: dict
) -> None:
    turn = _start_turn(e2e_client, registered_user, chat)
    await asyncio.wait_for(held_agent.reached.wait(), 30)

    async with session_factory() as deleting:
        await deleting.execute(
            update(Conversation).where(Conversation.id == chat).values(deleted_at=datetime.now(UTC))
        )
        held_agent.release.set()
        await someone_waits_for_a_lock()
        assert not turn.done()
        await deleting.commit()

    answer = await asyncio.wait_for(turn, 15)
    assert answer.json()["error"]["code"] == "CONVERSATION_DELETED"
    assert await message_count(chat) == 0


@pytest.mark.asyncio
async def test_a_delete_waits_for_a_turn_being_saved_and_cancels_its_approval(
    chat: str, e2e_client: AsyncClient, registered_user: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    held, check = _Held(), ChatService._ensure_not_deleted

    async def check_then_wait(self, conversation_id):
        await check(self, conversation_id)
        await held.wait()

    monkeypatch.setattr(ChatService, "_ensure_not_deleted", check_then_wait)
    turn = _start_turn(e2e_client, registered_user, chat)
    await asyncio.wait_for(held.reached.wait(), 30)

    deleting = asyncio.create_task(delete_conversation(e2e_client, chat, registered_user))
    await someone_waits_for_a_lock()
    assert not deleting.done()
    held.release.set()

    answer = await asyncio.wait_for(turn, 15)
    assert (await asyncio.wait_for(deleting, 15)).status_code == 204
    assert answer.status_code == 200, answer.text
    approval = answer.json()["data"]["assistant_message"]["metadata"]["approval"]
    shown = await _approval(approval["approval_id"])
    assert shown[0] == "cancelled"


@pytest.mark.asyncio
async def test_a_turn_that_summarized_does_not_hold_the_delete(
    chat: str,
    held_agent: _Held,
    e2e_client: AsyncClient,
    registered_user: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The summary used to lock the conversation for the rest of the turn."""

    from tests.e2e.test_summarization_usage import SUMMARY, _seed_long_history

    async def summary(self, **_kwargs):
        return SUMMARY

    await _seed_long_history(chat)
    monkeypatch.setattr(ConversationSummarizationService, "_summarize", summary)
    turn = _start_turn(e2e_client, registered_user, chat)
    await asyncio.wait_for(held_agent.reached.wait(), 30)
    async with session_factory() as session:
        conversation = await session.get(Conversation, chat)
        assert conversation is not None and conversation.rolling_summary == SUMMARY

    await asyncio.wait_for(delete_conversation(e2e_client, chat, registered_user), 5)
    await asyncio.wait_for(turn, 10)


@pytest.mark.asyncio
async def test_a_stalled_worker_that_writes_after_the_first_pass(
    scope: Scope, chat: str, e2e_client: AsyncClient, registered_user: dict
) -> None:
    await start_pending_send(e2e_client, user=registered_user, conversation_id=chat)
    (run,) = await runs_of(chat)
    await delete_conversation(e2e_client, chat, registered_user)
    await scope.confirm()
    cleanup = scope.cleanup()
    assert await cleanup.run() == {"deleted": 1}

    await write_late(run.thread_id)

    # Before the run's time limit the row stays, and so does the check to come.
    assert not await cleanup.run()
    assert [r.thread_id for r in await runs_of(chat)] == [run.thread_id]

    await pass_time_limit(run.thread_id)
    assert await cleanup.run() == {"late_write": 1}
    assert not await has_state(run.thread_id)
    assert await runs_of(chat) != []
    # Only a check that finds nothing ends it.
    assert await cleanup.run() == {"finished": 1}
    assert await runs_of(chat) == []
    assert not await cleanup.run()


@pytest.mark.asyncio
async def test_only_the_deleted_conversation_loses_its_state(
    scope: Scope,
    chat: str,
    script: list,
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
) -> None:
    kept = await new_conversation(e2e_client, registered_user)
    others = await new_conversation(e2e_client, second_registered_user)
    scope.ids.update({kept, others})
    script[:] = [script[0]] * 3
    for user, conversation in (
        (registered_user, chat),
        (registered_user, kept),
        (second_registered_user, others),
    ):
        await start_pending_send(e2e_client, user=user, conversation_id=conversation)

    # Not theirs to delete.
    refused = await e2e_client.delete(
        f"/api/v1/conversations/{others}", headers=registered_user["headers"]
    )
    assert refused.status_code in (403, 404)
    await delete_conversation(e2e_client, chat, registered_user)
    await scope.confirm()
    assert await scope.cleanup().run() == {"deleted": 1}

    assert not await has_state((await runs_of(chat))[0].thread_id)
    for conversation in (kept, others):
        (run,) = await runs_of(conversation)
        assert await has_state(run.thread_id)
        assert run.state_deleted_at is None
