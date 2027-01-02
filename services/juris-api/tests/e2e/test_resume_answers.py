"""
E2E: a resumed turn keeps the decisions its agent made before the pause, and the
result of an approved send reaches only the proposal it was approved for. One
that was never approved gets a card of its own, or ends the step when the turn
has already written to that recipient.

A real process killed after its second pause: test_approval_processes.py.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Connection, inspect, text

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.observability import tracing
from adapters.observability.logger import _build_formatter
from adapters.observability.telemetry import SafeExceptionExporter
from adapters.persistence.sqlalchemy.session import admin_engine
from agentic.agents.base import BaseAgent
from agentic.agents.runtime import continuation, execution, replay
from agentic.agents.runtime.continuation import (
    EDITED_NOTE,
    MAY_BE_SENT_MESSAGE,
    SENT_BEFORE_MESSAGE,
)
from agentic.execution.executor import Executor
from agentic.execution.session import ExecutionSession
from agentic.orchestration.orchestrator import AIOrchestrator
from agentic.tools.search_engine.case_law_search import CaseLawSearchTool
from application.services.action_workflow import ActionWorkflowService
from application.services.message import MessageService
from core.enums import AgentActionStatusEnum
from core.exceptions.client import ClientInvalidResponseError
from core.exceptions.mcp import MCPToolCallError
from core.utils.canonical_json import call_hash, canonical_json
from tests.e2e.deletion_helpers import saved_state
from tests.e2e.hitl_helpers import (
    DRAFT,
    DRAFTS,
    FINAL_ANSWER,
    SENT_TEXT,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    send_decision,
    sent_arguments,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import fetch_action

REVISION = (
    "adapters.persistence.sqlalchemy.migrations.versions."
    "57f2fc5962c5_add_proposal_number_to_agent_actions"
)
FIRST = dict(DRAFT)
SECOND = {**DRAFT, "to": "second@example.org"}
REWORDED = {**DRAFT, "body": "A reminder: your signature is still missing."}


class Turn:
    def __init__(self, client: AsyncClient, user: dict, conversation_id: str) -> None:
        self._client = client
        self._user = user
        self._conversation_id = conversation_id
        self.decisions: list[Any] = []
        # What the agent was shown at each LLM call.
        self.seen: list[list[str]] = []
        self.told: list[str] = []
        self.calls: list[dict[str, Any]] = []

    @property
    def sent(self) -> list[dict[str, Any]]:
        return [call["arguments"] for call in self.calls]

    def will_decide(self, *drafts: dict[str, Any] | None) -> None:
        """
        What the agent decides next, one per LLM call; None is its answer.
        Nothing may be left of what it was to decide before.
        """

        assert self.decisions == [], "the agent was asked less often than scripted"
        self.decisions[:] = [
            final_decision() if draft is None else send_decision(draft) for draft in drafts
        ]

    async def ask(self) -> str:
        approval = await start_pending_send(
            self._client, user=self._user, conversation_id=self._conversation_id
        )
        return str(approval["approval_id"])

    async def approve(self, approval_id: str) -> dict[str, Any]:
        return await self.decide(approval_id, decision="approve")

    async def decide(self, approval_id: str, **decision: Any) -> dict[str, Any]:
        return await self._post(f"/api/v1/approvals/{approval_id}", json=decision)

    async def retry(self, approval_id: str) -> dict[str, Any]:
        return await self._post(f"/api/v1/approvals/{approval_id}/resume")

    async def _post(self, url: str, **request: Any) -> dict[str, Any]:
        response = await self._client.post(url, headers=self._user["headers"], **request)
        assert response.status_code == 200, response.text
        return dict(response.json()["data"])

    async def last(self) -> dict[str, Any]:
        response = await self._client.get(
            f"/api/v1/conversations/{self._conversation_id}/messages",
            headers=self._user["headers"],
        )
        assert response.status_code == 200, response.text
        return dict(response.json()["data"]["items"][-1])

    async def new_card(self, *, after: str) -> str:
        """The card the turn now waits on, which must be another one."""

        last = await self.last()
        card = last["metadata"].get("approval")
        assert card is not None, f"no card; the agent answered: {last['content']!r}"
        assert card["approval_id"] != after
        assert card["status"] == "waiting"
        return str(card["approval_id"])


@pytest_asyncio.fixture
async def turn(
    e2e_client: AsyncClient, registered_user: dict, conversation_id: str
) -> AsyncIterator[Turn]:
    turn = Turn(e2e_client, registered_user, conversation_id)
    async with legal_agent_may_send():
        with scripted_boundaries(turn.decisions, turn.calls):
            scripted_reason = BaseAgent._reason

            async def reason(self: BaseAgent, *, request: Any, context: Any = ()) -> Any:
                turn.seen.append([item.content for item in context])
                turn.told.append("\n".join(str(item) for item in context))
                return await scripted_reason(self, request=request, context=context)

            async def search(self: CaseLawSearchTool, *, query: str, **_: Any) -> str:
                turn.calls.append({"tool_name": "search", "arguments": {"query": query}})
                return "Nothing found."

            with (
                patch.object(BaseAgent, "_reason", reason),
                patch.object(CaseLawSearchTool, "execute", search),
            ):
                yield turn
            assert turn.decisions == [], "the agent was asked less often than scripted"


def _fails_once(owner: type, method: str, error: Exception | None = None) -> Any:
    original = getattr(owner, method)
    failed = False

    async def fake(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal failed
        if not failed:
            failed = True
            raise error or RuntimeError(f"{method} failed")
        return await original(self, *args, **kwargs)

    return patch.object(owner, method, fake)


async def _finishes_with(turn: Turn, approval_id: str, draft: dict[str, str]) -> None:
    """The new card is for ``draft``, and approving it sends exactly that."""

    action = await fetch_action(approval_id)
    assert action.status is AgentActionStatusEnum.PENDING_APPROVAL
    assert action.parameters == draft

    before = list(turn.sent)
    turn.will_decide(None)
    done = await turn.approve(approval_id)
    assert (done["resume_status"], done["send_outcome"]) == ("completed", "sent")
    assert turn.sent == [*before, sent_arguments(draft)]
    assert (await turn.last())["content"] == FINAL_ANSWER


async def _breaks_after_the_send(turn: Turn, approval_id: str, owner: type, method: str) -> None:
    before = list(turn.sent)
    with _fails_once(owner, method):
        broken = await turn.approve(approval_id)
    assert (broken["resume_status"], broken["send_outcome"]) == ("failed", "sent")
    assert len(turn.sent) == len(before) + 1


async def _completes(turn: Turn, approval_id: str) -> None:
    sent = list(turn.sent)
    retried = await turn.retry(approval_id)
    assert (retried["resume_status"], retried["send_outcome"]) == ("completed", "sent")
    assert turn.sent == sent


@contextmanager
def _decisions_not_saved() -> Iterator[None]:
    """The turn pauses without its decision, as if that had been lost."""

    async def just_do_it(name: str, work: Any) -> Any:
        return await work()

    with patch.object(execution, "saved_step", just_do_it):
        yield


@contextmanager
def before_verdicts_were_saved() -> Iterator[None]:
    """Turns start as in the release before MCP-15: without a saved_steps version."""

    initial = ExecutionSession._build_initial_state

    def without_version(self: ExecutionSession) -> Any:
        state = dict(initial(self))
        del state["saved_steps"]
        return state

    with patch.object(ExecutionSession, "_build_initial_state", without_version):
        yield


@contextmanager
def _older_release() -> Iterator[None]:
    """
    Pauses as before decisions were saved: other saved steps, and no number in
    the card's payload.
    """

    real = replay.saved_step

    async def old_name(name: str, work: Any) -> Any:
        return await real({"run_tool": "run_tool_task"}.get(name, "read_sent_calls_task"), work)

    extract = ExecutionSession._extract_interrupted_action

    def without_number(**kwargs: Any) -> Any:
        action = extract(**kwargs)
        return action and replace(action, proposal_number=None)

    with (
        before_verdicts_were_saved(),
        _decisions_not_saved(),
        patch.object(continuation, "saved_step", old_name),
        patch.object(ExecutionSession, "_extract_interrupted_action", staticmethod(without_number)),
    ):
        yield


async def test_the_decision_is_not_made_again_after_an_approval(turn: Turn) -> None:
    turn.will_decide(FIRST)
    approval_id = await turn.ask()
    assert len(turn.seen) == 1

    turn.will_decide(None)
    done = await turn.approve(approval_id)

    assert (done["resume_status"], done["send_outcome"]) == ("completed", "sent")
    assert len(turn.seen) == 2, "one LLM call for the send, one for the answer"
    assert turn.sent == [sent_arguments(FIRST)]
    assert (await turn.last())["content"] == FINAL_ANSWER


async def test_the_decision_is_stored_before_the_card_is(turn: Turn) -> None:
    """The card is written by ActionWorkflowService.prepare(), after the graph has paused."""

    stored: list[bytes] = []
    prepare = ActionWorkflowService.prepare

    async def look_first(self: Any, *, action: Any, **kwargs: Any) -> Any:
        stored.append(await saved_state(action.thread_id))
        return await prepare(self, action=action, **kwargs)

    turn.will_decide(FIRST)
    with patch.object(ActionWorkflowService, "prepare", look_first):
        await turn.ask()

    assert len(stored) == 1
    assert b"tool_call" in stored[0]
    assert FIRST["body"].encode() in stored[0]


async def test_no_card_when_the_decision_cannot_be_saved(turn: Turn) -> None:
    save = AsyncPostgresSaver.aput_writes

    async def fails_for_decisions(self: Any, config: Any, writes: Any, *args: Any) -> None:
        if any("decision" in value for _, value in writes if isinstance(value, dict)):
            raise RuntimeError("no connection")
        await save(self, config, writes, *args)

    turn.will_decide(FIRST)
    with (
        patch.object(AsyncPostgresSaver, "aput_writes", fails_for_decisions),
        pytest.raises((AssertionError, RuntimeError)),
    ):
        await turn.ask()

    # No answer at all: the user sends the question again.
    with pytest.raises(IndexError):
        await turn.last()


async def test_a_crash_after_the_second_pause_does_not_answer_the_second_proposal(
    turn: Turn,
) -> None:
    """The graph waits for the second approval, which was never saved."""

    turn.will_decide(FIRST)
    first = await turn.ask()

    turn.will_decide(SECOND)
    await _breaks_after_the_send(turn, first, MessageService, "create")

    turn.will_decide()  # both decisions are saved
    await _completes(turn, first)
    second = await turn.new_card(after=first)
    await _finishes_with(turn, second, SECOND)


async def test_a_resume_that_fails_in_the_graph_does_not_answer_the_second_proposal(
    turn: Turn,
) -> None:
    """The agent had the first result, and broke before it decided anything else."""

    turn.will_decide(FIRST)
    first = await turn.ask()

    asked = asyncio.Event()

    async def never_answers(self: BaseAgent, **_: Any) -> Any:
        asked.set()
        await asyncio.Event().wait()

    async def stopped(self: ExecutionSession, **kwargs: Any) -> Any:
        """As the graph's time limit does it."""

        running = asyncio.create_task(resume(self, **kwargs))
        await asked.wait()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        raise RuntimeError("the graph was stopped")

    resume = ExecutionSession.resume

    with (
        patch.object(BaseAgent, "_reason", never_answers),
        patch.object(ExecutionSession, "resume", stopped),
    ):
        broken = await turn.approve(first)
    assert (broken["resume_status"], broken["send_outcome"]) == ("failed", "sent")
    assert turn.sent == [sent_arguments(FIRST)]

    # Also to the recipient it has just written to: this is a new message.
    turn.will_decide(REWORDED)
    await _completes(turn, first)
    second = await turn.new_card(after=first)
    await _finishes_with(turn, second, REWORDED)


async def test_a_retry_with_the_same_proposal_still_finishes(turn: Turn) -> None:
    """The answer does reach the proposal it belongs to."""

    turn.will_decide(FIRST)
    first = await turn.ask()
    await _breaks_after_the_send(turn, first, Executor, "resume")

    turn.will_decide(None)
    await _completes(turn, first)
    assert (await turn.last())["content"] == FINAL_ANSWER
    assert turn.sent == [sent_arguments(FIRST)]


async def test_two_people_get_two_cards_and_two_messages(turn: Turn) -> None:
    turn.will_decide(FIRST)
    first = await turn.ask()

    turn.will_decide(SECOND)
    await turn.approve(first)
    second = await turn.new_card(after=first)
    assert turn.sent == [sent_arguments(FIRST)]

    await _finishes_with(turn, second, SECOND)
    assert turn.sent == [sent_arguments(FIRST), sent_arguments(SECOND)]


async def test_one_person_can_get_two_different_messages_in_a_turn(turn: Turn) -> None:
    """The normal case: the decisions are saved, so nothing is taken for a repeat."""

    turn.will_decide(FIRST)
    first = await turn.ask()

    turn.will_decide(REWORDED)
    await turn.approve(first)
    second = await turn.new_card(after=first)
    assert turn.sent == [sent_arguments(FIRST)]

    await _finishes_with(turn, second, REWORDED)
    assert turn.sent == [sent_arguments(FIRST), sent_arguments(REWORDED)]


async def test_no_tool_runs_twice_after_a_resume(turn: Turn) -> None:
    """Reads before, between and after two sends, each resumed in turn."""

    def read(query: str) -> Any:
        return send_decision({"query": query}, tool_name="case_law_search")

    turn.decisions.extend([read("one"), read("two"), send_decision(FIRST)])
    first = await turn.ask()
    turn.decisions.extend([read("three"), send_decision(SECOND)])
    await turn.approve(first)
    second = await turn.new_card(after=first)
    turn.decisions.extend([read("four"), final_decision()])
    await turn.approve(second)

    assert (await turn.last())["content"] == FINAL_ANSWER
    assert [call["arguments"].get("query") or call["arguments"]["to"] for call in turn.calls] == [
        "one",
        "two",
        [FIRST["to"]],
        "three",
        [SECOND["to"]],
        "four",
    ]
    assert len(turn.seen) == 7


async def test_a_failed_model_call_before_the_pause_does_not_shift_the_decisions(
    turn: Turn,
) -> None:
    with _fails_once(BaseAgent, "_reason", ClientInvalidResponseError("not JSON")):
        turn.will_decide(FIRST)
        approval_id = await turn.ask()

    turn.will_decide(None)
    done = await turn.approve(approval_id)
    assert (done["resume_status"], done["send_outcome"]) == ("completed", "sent")
    assert turn.sent == [sent_arguments(FIRST)]


async def test_the_agent_is_told_what_an_edited_draft_became(turn: Turn) -> None:
    edit = {"to": "colleague@example.org", "body": "Changed by the user."}
    turn.will_decide(FIRST)
    approval_id = await turn.ask()

    turn.will_decide(None)
    await turn.decide(approval_id, decision="edit", edited_payload=edit)

    assert turn.sent == [sent_arguments({**FIRST, **edit})]
    assert SENT_TEXT in turn.seen[-1]
    assert EDITED_NOTE in turn.told[-1]
    assert canonical_json({**FIRST, **edit}) in turn.told[-1]


async def test_an_unedited_draft_is_not_reported_as_edited(turn: Turn) -> None:
    turn.will_decide(FIRST)
    approval_id = await turn.ask()
    turn.will_decide(None)
    await turn.approve(approval_id)

    assert SENT_TEXT in turn.seen[-1]
    assert EDITED_NOTE not in turn.told[-1]


@pytest.mark.parametrize("pauses", [_decisions_not_saved, _older_release])
async def test_a_reworded_message_to_the_same_recipient_ends_the_step(
    turn: Turn, pauses: Any
) -> None:
    with pauses():
        turn.will_decide(FIRST)
        first = await turn.ask()
        await _breaks_after_the_send(turn, first, AIOrchestrator, "resume")

    turn.will_decide(REWORDED)
    await _completes(turn, first)

    last = await turn.last()
    assert "approval" not in last["metadata"]
    assert last["content"] == SENT_BEFORE_MESSAGE.format(message=f'email "{FIRST["subject"]}"')
    assert turn.sent == [sent_arguments(FIRST)]


async def test_the_same_person_written_differently_is_the_same_recipient(turn: Turn) -> None:
    with _decisions_not_saved():
        turn.will_decide({**FIRST, "to": "a@x.com"})
        first = await turn.ask()
        await _breaks_after_the_send(turn, first, AIOrchestrator, "resume")

    # Only the case can differ: email_send takes no address with a name.
    turn.will_decide({**REWORDED, "to": "A@X.com"})
    await _completes(turn, first)

    last = await turn.last()
    assert "approval" not in last["metadata"]
    assert last["content"] == SENT_BEFORE_MESSAGE.format(message=f'email "{FIRST["subject"]}"')


async def test_a_slack_message_is_named_by_its_card(turn: Turn) -> None:
    post = DRAFTS["slack_post"]
    with _decisions_not_saved():
        turn.decisions.append(send_decision(post, tool_name="slack_post"))
        first = await turn.ask()
        await _breaks_after_the_send(turn, first, AIOrchestrator, "resume")

    turn.decisions.append(send_decision({**post, "text": "Reworded."}, tool_name="slack_post"))
    await _completes(turn, first)

    last = await turn.last()
    assert "approval" not in last["metadata"]
    assert last["content"] == (
        "Your Slack message on the approval card above was already sent. I then drafted a "
        "different version of it, which I did not send. Ask me again if you want to send another one."
    )


async def test_the_message_named_is_the_one_the_user_sent(turn: Turn) -> None:
    with _decisions_not_saved():
        turn.will_decide(FIRST)
        first = await turn.ask()
        with _fails_once(AIOrchestrator, "resume"):
            await turn.decide(
                first, decision="edit", edited_payload={**SECOND, "subject": "Changed"}
            )

    turn.will_decide(REWORDED)
    await _completes(turn, first)

    last = await turn.last()
    assert "approval" not in last["metadata"]
    assert last["content"] == SENT_BEFORE_MESSAGE.format(message='email "Changed"')
    assert turn.sent == [sent_arguments({**SECOND, "subject": "Changed"})]


@pytest.mark.parametrize("pauses", [_decisions_not_saved, _older_release])
async def test_a_reworded_message_after_an_unknown_send_ends_the_step(
    turn: Turn, pauses: Any
) -> None:
    async def lost(self: MCPServerRegistry, **call: Any) -> Any:
        turn.calls.append(call)
        raise MCPToolCallError("connection lost")

    with pauses():
        turn.will_decide(FIRST)
        first = await turn.ask()

    turn.will_decide(REWORDED)
    with patch.object(MCPServerRegistry, "call_tool", lost):
        done = await turn.approve(first)
    assert (done["resume_status"], done["send_outcome"]) == ("completed", "unknown")

    last = await turn.last()
    assert "approval" not in last["metadata"]
    assert last["content"] == MAY_BE_SENT_MESSAGE.format(message=f'email "{FIRST["subject"]}"')
    assert turn.sent == [sent_arguments(FIRST)]


@pytest.mark.parametrize("pauses", [_decisions_not_saved, _older_release])
async def test_another_recipient_gets_a_new_card_and_nothing_is_sent(
    turn: Turn, pauses: Any
) -> None:
    with pauses():
        turn.will_decide(FIRST)
        first = await turn.ask()
        await _breaks_after_the_send(turn, first, AIOrchestrator, "resume")

    turn.will_decide(SECOND)
    await _completes(turn, first)
    second = await turn.new_card(after=first)
    # By now SECOND counts as sent to its own recipient; it must still finish.
    await _finishes_with(turn, second, SECOND)


async def test_a_reworded_message_after_a_rejection_gets_a_new_card(turn: Turn) -> None:
    with _decisions_not_saved():
        turn.will_decide(FIRST)
        first = await turn.ask()

    turn.will_decide(REWORDED)
    await turn.decide(first, decision="reject")
    second = await turn.new_card(after=first)
    assert turn.sent == []
    await _finishes_with(turn, second, REWORDED)


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_a_turn_paused_by_an_older_release_still_finishes(turn: Turn, decision: str) -> None:
    """It asks the model again, which here decides the same."""

    def read(query: str) -> Any:
        return send_decision({"query": query}, tool_name="case_law_search")

    before_the_pause = [read("one"), read("two"), send_decision(FIRST)]
    with _older_release():
        turn.decisions.extend(before_the_pause)
        approval_id = await turn.ask()
        assert (await fetch_action(approval_id)).proposal_number is None

    turn.decisions.extend(before_the_pause)
    if decision == "approve":
        turn.decisions.append(final_decision())
    done = await turn.decide(approval_id, decision=decision)

    assert done["resume_status"] == "completed"
    sends = [call for call in turn.sent if "to" in call]
    assert sends == ([sent_arguments(FIRST)] if decision == "approve" else [])
    assert "approval" not in (await turn.last())["metadata"]
    if decision == "approve":
        assert (await turn.last())["content"] == FINAL_ANSWER


@pytest.fixture
def leaked(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], str]]:
    """Everything logged and traced during the test, as one text."""

    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SafeExceptionExporter(exported)))
    monkeypatch.setattr(tracing, "get_application_tracer", lambda: provider.get_tracer("test"))

    def text() -> str:
        spans = exported.get_finished_spans()
        assert spans, "nothing was traced: this test checks nothing"
        formatter = _build_formatter("json")
        return "\n".join(
            [*(formatter.format(r) for r in caplog.records), *(span.to_json() for span in spans)]
        )

    with caplog.at_level(logging.DEBUG):
        yield text


def _no_draft_in(text: str, *drafts: dict[str, str]) -> None:
    for draft in drafts:
        for value in (*draft.values(), call_hash("email_send", draft)):
            assert value not in text


async def test_no_recipient_or_text_in_logs_and_spans(
    turn: Turn, leaked: Callable[[], str]
) -> None:
    """Over a pause, a resume that breaks, its retry, and an answer for another proposal."""

    turn.will_decide(FIRST)
    first = await turn.ask()
    turn.will_decide(SECOND)
    await _breaks_after_the_send(turn, first, MessageService, "create")
    turn.will_decide()
    await _completes(turn, first)
    second = await turn.new_card(after=first)
    await _finishes_with(turn, second, SECOND)

    text = leaked()
    assert "A decision on another proposal reached this one" in text
    _no_draft_in(text, FIRST, SECOND)


async def test_the_subject_the_user_is_shown_is_not_in_logs_or_spans(
    turn: Turn, leaked: Callable[[], str]
) -> None:
    with _decisions_not_saved():
        turn.will_decide(FIRST)
        first = await turn.ask()
        await _breaks_after_the_send(turn, first, AIOrchestrator, "resume")
    turn.will_decide(REWORDED)
    await _completes(turn, first)

    assert FIRST["subject"] in (await turn.last())["content"]
    text = leaked()
    assert "this turn already sent to the same recipient" in text
    _no_draft_in(text, FIRST, REWORDED)


async def test_the_proposal_number_migration_both_ways() -> None:
    """In one transaction that is rolled back, so the test database keeps its schema."""

    await admin_engine.dispose()
    revision = importlib.import_module(REVISION)

    def has_column(connection: Connection) -> bool:
        return "proposal_number" in {
            column["name"] for column in inspect(connection).get_columns("agent_actions")
        }

    def both_ways(connection: Connection) -> None:
        connection.execute(text("set local lock_timeout = '5s'"))
        assert has_column(connection)
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert not has_column(connection)
            revision.upgrade()
        assert has_column(connection)

    async with admin_engine.connect() as connection:
        await connection.run_sync(both_ways)
        await connection.rollback()
    await admin_engine.dispose()
