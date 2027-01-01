"""
Unit tests for HitlResumeService.

The approval decision is committed before this service runs, so
resume_after_decision() must never raise, and a failure must be rolled
back, recorded on the AgentAction, and reported as FAILED. An approved
(or edited) call runs once with the approved parameters, and its result
is committed before the graph resumes, so retry() never runs it twice.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from itertools import chain, repeat
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from sqlalchemy.exc import MissingGreenlet

from adapters.persistence.sqlalchemy.repositories.agent_action import ClaimedAction
from agentic.orchestration.schemas.response import ResponseMetadata
from agentic.tools.result import NOT_SENT_KEY, OUTCOME_UNKNOWN_KEY, REFUSED_KEY, ToolResult
from application.services import hitl_resume
from application.services.hitl_resume import HitlResumeResult, HitlResumeService
from application.services.token_quota import TokenQuotaService
from config.settings import get_settings
from core.dto.agent_action import ProposalAnswer
from core.enums import (
    AgentActionStatusEnum,
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    SendOutcomeEnum,
)
from core.exceptions.approval import (
    ApprovalError,
    ApprovalOutcomeUnknownError,
    ApprovalResumeInProgressError,
    ApprovalResumeNotAllowedError,
    ApprovalSendExpiredError,
)
from core.exceptions.registry import ToolNotFoundError
from core.quota import QuotaStatus, QuotaWindowStatus
from core.request_context import bind_request_context, current_request_context
from core.usage import record_llm_usage, usage_scope
from core.utils.canonical_json import call_hash

APPROVAL_ID = "appr_" + "a" * 32
ROLES = ("member",)
ACTION_ID = "actn_" + "b" * 32
# The request id of the chat turn that paused for the approval.
ORIGINAL_TURN = UUID("0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")
DRAFT = {"to": "client@example.org", "subject": "Notice", "body": "Please sign."}
SENT = ToolResult(
    tool_name="email_send",
    success=True,
    content="Message sent.",
    evidence=(),
    execution_metadata={},
    error=None,
)


class _EveryCall:
    """reported_calls of an answer that tells of whatever was approved."""

    def __contains__(self, _: object) -> bool:
        return True


EVERY_CALL = _EveryCall()


class _Action:
    """
    Stands in for an AgentAction loaded on the request's session.

    After the session rolls back, reading any attribute raises
    MissingGreenlet, which is what an expired ORM instance does when
    it lazy-loads outside the async context.
    """

    def __init__(self, state: dict) -> None:
        object.__setattr__(self, "_state", state)
        object.__setattr__(
            self,
            "_values",
            {
                "id": ACTION_ID,
                "plan_snapshot": {"steps": []},
                "message_id": "evt-1",
                "thread_id": "thread-1",
                "user_id": "user-1",
                "agent_id": "contract",
                "tool_name": "email_send",
                "parameters": dict(DRAFT),
                "proposal_number": 2,
                "status": AgentActionStatusEnum.PENDING_APPROVAL,
                "result": None,
                "executed_at": None,
                "updated_at": datetime.now(UTC),
                "to_dto": lambda: "action-dto",
            },
        )

    def __getattr__(self, name: str):
        if self._state["rolled_back"]:
            raise MissingGreenlet("greenlet_spawn has not been called")
        return self._values[name]

    def __setattr__(self, name: str, value) -> None:
        self._values[name] = value


@pytest.fixture
def state() -> dict:
    return {"rolled_back": False}


@pytest.fixture
def session(state: dict) -> MagicMock:
    session = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()

    async def rollback() -> None:
        state["rolled_back"] = True

    session.rollback = AsyncMock(side_effect=rollback)
    return session


@pytest.fixture
def loaded_action(state: dict) -> _Action:
    return _Action(state)


@pytest.fixture
def refetched_action() -> SimpleNamespace:
    return SimpleNamespace(
        id=ACTION_ID,
        message_id="evt-1",
        tool_name="email_send",
        parameters=dict(DRAFT),
        status=AgentActionStatusEnum.EXECUTING,
        result=None,
        updated_at=datetime.now(UTC),
    )


@pytest.fixture
def repository(loaded_action: _Action, refetched_action: SimpleNamespace) -> MagicMock:
    repository = MagicMock()
    repository.get = AsyncMock(side_effect=chain([loaded_action], repeat(refetched_action)))
    # The atomic claim (see test_hitl_resume_concurrency.py for the real one).
    repository.claim_resume = AsyncMock(
        return_value=ClaimedAction(user_id="user-1", has_result=False)
    )
    repository.lock_active_conversation = AsyncMock(return_value=True)
    return repository


@pytest.fixture
def orchestrator() -> MagicMock:
    orchestrator = MagicMock()
    orchestrator.run_approved_tool = AsyncMock(return_value=SENT)
    orchestrator.resume = AsyncMock(
        side_effect=_spending(
            result=SimpleNamespace(
                content="done",
                approval=None,
                metadata=ResponseMetadata(),
                usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=300),
                reported_calls=EVERY_CALL,
            )
        )
    )
    orchestrator.describe_message = AsyncMock(return_value='email "S"')
    return orchestrator


def _spending(*, result=None, error: Exception | None = None):
    """
    A fake AIOrchestrator.resume() that makes LLM calls worth 1200 input
    and 300 output tokens, the way the real one counts them (a usage
    scope), then returns result or raises error.
    """

    async def resume(**_kwargs):
        with usage_scope():
            record_llm_usage(
                provider="groq",
                model="test",
                prompt_tokens=1200,
                completion_tokens=300,
                total_tokens=1500,
            )
        if error is not None:
            raise error
        return result

    return resume


@pytest.fixture
def authorization() -> MagicMock:
    authorization = MagicMock()
    authorization.authorize_action = AsyncMock(
        return_value=SimpleNamespace(is_allowed=True, reason="Action is authorized.")
    )
    return authorization


@pytest.fixture
def token_quota() -> MagicMock:
    quota = MagicMock()
    quota.read = AsyncMock(return_value=None)
    quota.turn_warning = TokenQuotaService.turn_warning
    return quota


def free_slots() -> MagicMock:
    """No limit is reached (the counting: tests/e2e/test_send_limits.py)."""

    slots = MagicMock()
    slots.take = AsyncMock(return_value=None)
    slots.give_back = AsyncMock()
    return slots


@pytest.fixture
def service(
    session: MagicMock,
    repository: MagicMock,
    orchestrator: MagicMock,
    authorization: MagicMock,
    token_quota: MagicMock,
) -> HitlResumeService:
    events = MagicMock()
    events.get_by_id = AsyncMock(
        return_value=SimpleNamespace(id="evt-1", conversation_id="conv-1", request_id=ORIGINAL_TURN)
    )
    events.create = AsyncMock()
    return HitlResumeService(
        session=session,
        agent_action_repository=repository,
        message_service=events,
        orchestrator=orchestrator,
        action_workflow_service=MagicMock(),
        authorization_service=authorization,
        token_quota=token_quota,
        send_slots=free_slots(),
        memory_extraction_scheduler=MagicMock(),
    )


@pytest.fixture(autouse=True)
def _plan():
    with patch.object(hitl_resume, "deserialize_plan", return_value=MagicMock()):
        yield


async def _resume_result(
    service: HitlResumeService,
    decision=ApprovalDecisionEnum.APPROVE,
    edited_payload: dict | None = None,
) -> HitlResumeResult:
    return await service.resume_after_decision(
        approval_id=APPROVAL_ID,
        agent_action_id=ACTION_ID,
        decision_type=decision,
        decided_at=datetime.now(UTC),
        roles=ROLES,
        edited_payload=edited_payload,
    )


async def _resume(
    service: HitlResumeService,
    decision=ApprovalDecisionEnum.APPROVE,
    edited_payload: dict | None = None,
) -> HitlResumeStatusEnum:
    return (await _resume_result(service, decision, edited_payload)).status


@pytest.mark.asyncio
async def test_successful_resume_commits_and_reports_completed(
    service: HitlResumeService, session: MagicMock, loaded_action: _Action
) -> None:
    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    # The claim, the stored call result, the finished turn.
    assert session.commit.await_count == 3
    session.rollback.assert_not_awaited()
    assert loaded_action.status is AgentActionStatusEnum.COMPLETED
    assert loaded_action.result["tool_result"] == SENT.to_dict()
    assert loaded_action.result["send_outcome"] == "sent"
    assert loaded_action.result["content"] == "done"


@pytest.mark.asyncio
async def test_the_resumed_turn_s_calls_stay_on_the_original_turn(
    service: HitlResumeService, orchestrator: MagicMock
) -> None:
    """
    The resumed run's LLM calls are recorded (llm_call_token_usage) under
    the original turn's request id and conversation, so the query's usage
    sums both runs; the approval request's own id stays its own.
    """

    seen: list[tuple[str | None, str | None, str]] = []
    spend = _spending(
        result=SimpleNamespace(
            content="done",
            approval=None,
            usage=SimpleNamespace(),
            metadata=ResponseMetadata(),
            reported_calls=EVERY_CALL,
        )
    )

    async def resume(**kwargs):
        context = current_request_context()
        assert context is not None
        seen.append((context.turn_id, context.conversation_id, context.request_id))
        return await spend(**kwargs)

    orchestrator.resume.side_effect = resume

    with bind_request_context(request_id="approval-request"):
        await _resume(service)

    assert seen == [(str(ORIGINAL_TURN), "conv-1", "approval-request")]
    # The resumed answer message still gets an id of its own.
    message_request_id = service._message_service.create.await_args.kwargs["request_id"]
    assert str(message_request_id) not in (str(ORIGINAL_TURN), "approval-request")


@pytest.mark.asyncio
async def test_resume_failure_does_not_touch_expired_state_or_raise(
    service: HitlResumeService,
    orchestrator: MagicMock,
    session: MagicMock,
    refetched_action: SimpleNamespace,
) -> None:
    """
    The rollback expires the loaded action; the error path must not read
    it (MissingGreenlet) and must not raise, since the decision is
    already committed.
    """

    orchestrator.resume.side_effect = RuntimeError("resume failed")
    refetched_action.result = {"tool_result": SENT.to_dict(), "send_outcome": "sent"}

    result = await _resume_result(service)

    assert (result.status, result.send_outcome) == (
        HitlResumeStatusEnum.FAILED,
        SendOutcomeEnum.SENT,
    )
    assert result.can_retry
    session.rollback.assert_awaited_once()
    # The failure is recorded on a re-fetched action, in its own commit.
    assert refetched_action.status is AgentActionStatusEnum.FAILED
    assert refetched_action.result == {
        "tool_result": SENT.to_dict(),
        "send_outcome": "sent",
        "error": "RuntimeError",
        "approval_id": APPROVAL_ID,
        "send_reported": True,
    }
    # The claim, the stored call result, the failure record, the message about it.
    assert session.commit.await_count == 4


def _failed(**marks: object) -> ToolResult:
    return ToolResult(
        tool_name="email_send",
        success=False,
        content="",
        execution_metadata=marks,
        error="failed",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["tool_says_so", "tool_switched_off", "error_before_the_call"])
async def test_a_call_that_was_not_sent_leaves_the_approval_unused(
    service: HitlResumeService,
    orchestrator: MagicMock,
    authorization: MagicMock,
    refetched_action: SimpleNamespace,
    cause: str,
) -> None:
    """No stored result (the token's single use) and the graph stays paused."""

    error = "not_sent"
    if cause == "tool_says_so":
        orchestrator.run_approved_tool.return_value = _failed(**{NOT_SENT_KEY: True})
    elif cause == "tool_switched_off":
        orchestrator.run_approved_tool.side_effect = ToolNotFoundError(message="no such tool")
    else:
        authorization.authorize_action.side_effect = RuntimeError("db down")
        error = "RuntimeError"

    result = await _resume_result(service)

    assert result.status is HitlResumeStatusEnum.FAILED
    assert result.send_outcome is SendOutcomeEnum.NOT_SENT
    assert result.can_retry
    orchestrator.resume.assert_not_awaited()
    service._message_service.create.assert_not_awaited()
    assert refetched_action.status is AgentActionStatusEnum.FAILED
    assert refetched_action.result == {
        "error": error,
        "send_outcome": "not_sent",
        "approval_id": APPROVAL_ID,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_result", "outcome"),
    [
        (SENT, SendOutcomeEnum.SENT),
        (_failed(**{REFUSED_KEY: True}), SendOutcomeEnum.REFUSED),
        (_failed(**{OUTCOME_UNKNOWN_KEY: True}), SendOutcomeEnum.UNKNOWN),
        # A failure that doesn't say what happened proves nothing.
        (_failed(error_type="RuntimeError"), SendOutcomeEnum.UNKNOWN),
        (RuntimeError("connection reset"), SendOutcomeEnum.UNKNOWN),
    ],
)
async def test_the_call_s_outcome_is_stored_and_reported(
    service: HitlResumeService,
    orchestrator: MagicMock,
    loaded_action: _Action,
    tool_result: ToolResult | Exception,
    outcome: SendOutcomeEnum,
) -> None:
    orchestrator.run_approved_tool.side_effect = [tool_result]

    result = await _resume_result(service)

    assert (result.status, result.send_outcome) == (HitlResumeStatusEnum.COMPLETED, outcome)
    assert not result.can_retry
    assert loaded_action.result["send_outcome"] == outcome.value
    # The agent is told to stop exactly when nobody knows.
    marks = orchestrator.resume.await_args.kwargs["tool_result"].execution_metadata
    assert bool(marks.get(OUTCOME_UNKNOWN_KEY)) is (outcome is SendOutcomeEnum.UNKNOWN)


@pytest.mark.asyncio
async def test_a_call_that_takes_too_long_is_unknown(
    service: HitlResumeService, orchestrator: MagicMock, loaded_action: _Action
) -> None:
    async def hangs(**_kwargs):
        await asyncio.sleep(30)

    orchestrator.run_approved_tool.side_effect = hangs
    limit = SimpleNamespace(
        mcp_gateway=SimpleNamespace(approved_send_limit_s=0.01),
        send_limits=get_settings().send_limits,
    )

    with patch.object(hitl_resume, "get_settings", return_value=limit):
        result = await _resume_result(service)

    assert result.send_outcome is SendOutcomeEnum.UNKNOWN
    assert loaded_action.result["send_outcome"] == "unknown"


@pytest.mark.asyncio
async def test_an_unknown_send_stays_unknown_when_the_conversation_breaks(
    service: HitlResumeService, orchestrator: MagicMock, repository: MagicMock
) -> None:
    unknown = _failed(**{OUTCOME_UNKNOWN_KEY: True})
    orchestrator.run_approved_tool.return_value = unknown
    orchestrator.resume.side_effect = RuntimeError("resume failed")
    first = repository.get.side_effect.__next__()
    stored = SimpleNamespace(
        id=ACTION_ID,
        status=AgentActionStatusEnum.EXECUTING,
        result={"tool_result": unknown.to_dict(), "send_outcome": "unknown"},
        updated_at=datetime.now(UTC),
    )
    repository.get.side_effect = [first, stored]

    result = await _resume_result(service)

    assert result.status is HitlResumeStatusEnum.FAILED
    assert result.send_outcome is SendOutcomeEnum.UNKNOWN
    assert not result.can_retry


@pytest.mark.asyncio
async def test_a_result_that_fails_to_store_is_stored_on_a_second_try(
    service: HitlResumeService,
    orchestrator: MagicMock,
    session: MagicMock,
    state: dict,
    repository: MagicMock,
    loaded_action: _Action,
) -> None:
    """The connection was cut right after the send; a new one takes the result."""

    session.commit.side_effect = [None, RuntimeError("connection lost"), None, None]

    async def get(_action_id: str, *, fresh: bool = False) -> _Action:
        state["rolled_back"] = False  # reading the row reloads it
        return loaded_action

    repository.get.side_effect = get

    result = await _resume_result(service)

    assert (result.status, result.send_outcome) == (
        HitlResumeStatusEnum.COMPLETED,
        SendOutcomeEnum.SENT,
    )
    orchestrator.run_approved_tool.assert_awaited_once()
    assert loaded_action.result["send_outcome"] == "sent"


@pytest.mark.asyncio
@pytest.mark.parametrize("rollback_fails", [False, True])
async def test_a_send_whose_result_could_not_be_stored_is_unknown_and_stays_claimed(
    service: HitlResumeService,
    orchestrator: MagicMock,
    session: MagicMock,
    refetched_action: SimpleNamespace,
    rollback_fails: bool,
) -> None:
    """
    The message went out, then the database failed. Marking the action
    FAILED would let a plain retry send it again.
    """

    session.commit.side_effect = [None, RuntimeError("db down"), RuntimeError("db down"), None]
    session.invalidate = AsyncMock()
    if rollback_fails:
        session.rollback.side_effect = RuntimeError("connection is closed")

    result = await _resume_result(service)

    assert result.status is HitlResumeStatusEnum.FAILED
    assert result.send_outcome is SendOutcomeEnum.UNKNOWN
    assert not result.can_retry
    orchestrator.run_approved_tool.assert_awaited_once()
    orchestrator.resume.assert_not_awaited()
    assert refetched_action.status is AgentActionStatusEnum.EXECUTING
    assert session.commit.await_count == 4


@pytest.mark.asyncio
async def test_failure_to_record_the_failure_is_swallowed(
    service: HitlResumeService, orchestrator: MagicMock, repository: MagicMock
) -> None:
    orchestrator.resume.side_effect = RuntimeError("resume failed")
    repository.get.side_effect = [repository.get.side_effect.__next__(), RuntimeError("db down")]

    assert await _resume(service) is HitlResumeStatusEnum.FAILED


@pytest.mark.asyncio
async def test_failure_loading_the_action_is_reported_not_raised(
    service: HitlResumeService, repository: MagicMock
) -> None:
    repository.get.side_effect = RuntimeError("db down")

    assert await _resume(service) is HitlResumeStatusEnum.FAILED


@pytest.mark.asyncio
async def test_missing_action_is_reported_as_failed(
    service: HitlResumeService, repository: MagicMock, session: MagicMock
) -> None:
    repository.get.side_effect = None
    repository.get.return_value = None

    assert await _resume(service) is HitlResumeStatusEnum.FAILED
    session.commit.assert_awaited_once()  # the claim only


@pytest.mark.asyncio
async def test_undecided_approval_leaves_the_session_alone(
    service: HitlResumeService,
    session: MagicMock,
    repository: MagicMock,
) -> None:
    assert await _resume(service, None) is HitlResumeStatusEnum.NOT_RESUMED

    repository.get.assert_not_awaited()
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_approve_runs_the_proposed_draft_with_the_approval_as_token(
    service: HitlResumeService, orchestrator: MagicMock
) -> None:
    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    orchestrator.run_approved_tool.assert_awaited_once_with(
        # The agent stored with the action.
        agent_id="contract",
        tool_name="email_send",
        parameters=DRAFT,
        approval_token=APPROVAL_ID,
    )
    assert orchestrator.resume.await_args.kwargs["tool_result"] == SENT


@pytest.mark.asyncio
async def test_edit_runs_the_edited_draft(
    service: HitlResumeService, orchestrator: MagicMock
) -> None:
    """
    EDIT used to leave the conversation paused for good (NOT_RESUMED).
    """

    result = await _resume_result(
        service,
        ApprovalDecisionEnum.EDIT,
        edited_payload={"body": "Please sign by Friday."},
    )

    assert result.status is HitlResumeStatusEnum.COMPLETED
    assert orchestrator.run_approved_tool.await_args.kwargs["parameters"] == {
        **DRAFT,
        "body": "Please sign by Friday.",
    }
    # The paused step finds its proposal by what the agent proposed.
    assert orchestrator.resume.await_args.kwargs["proposal"] == ProposalAnswer(
        number=2,
        call_hash=call_hash("email_send", DRAFT),
        edited_to={**DRAFT, "body": "Please sign by Friday."},
    )


@pytest.mark.asyncio
async def test_reject_runs_nothing(service: HitlResumeService, orchestrator: MagicMock) -> None:
    assert await _resume(service, ApprovalDecisionEnum.REJECT) is HitlResumeStatusEnum.COMPLETED

    orchestrator.run_approved_tool.assert_not_awaited()
    assert orchestrator.resume.await_args.kwargs["approved"] is False
    assert orchestrator.resume.await_args.kwargs["tool_result"] is None


@pytest.mark.asyncio
async def test_a_stored_tool_result_is_reused_not_run_again(
    service: HitlResumeService, orchestrator: MagicMock, loaded_action: _Action
) -> None:
    loaded_action.result = {"tool_result": SENT.to_dict(), "approval_id": APPROVAL_ID}
    loaded_action.status = AgentActionStatusEnum.FAILED

    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    orchestrator.run_approved_tool.assert_not_awaited()
    assert orchestrator.resume.await_args.kwargs["tool_result"] == SENT


@pytest.mark.asyncio
async def test_failure_after_the_call_keeps_its_stored_result(
    service: HitlResumeService,
    orchestrator: MagicMock,
    refetched_action: SimpleNamespace,
) -> None:
    orchestrator.resume.side_effect = RuntimeError("resume failed")
    refetched_action.result = {"tool_result": SENT.to_dict(), "approval_id": APPROVAL_ID}

    assert await _resume(service) is HitlResumeStatusEnum.FAILED

    assert refetched_action.status is AgentActionStatusEnum.FAILED
    assert refetched_action.result["tool_result"] == SENT.to_dict()
    assert refetched_action.result["error"] == "RuntimeError"


def _approval(
    decision: ApprovalDecisionEnum | None = ApprovalDecisionEnum.APPROVE,
    edited_payload: dict | None = None,
    decided_ago: timedelta = timedelta(minutes=1),
) -> SimpleNamespace:
    return SimpleNamespace(
        approval_id=APPROVAL_ID,
        agent_action_id=ACTION_ID,
        status=ApprovalStatusEnum.APPROVED,
        decision_type=decision,
        decided_at=datetime.now(UTC) - decided_ago,
        edited_payload=edited_payload,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [AgentActionStatusEnum.FAILED, AgentActionStatusEnum.PENDING_APPROVAL],
)
async def test_retry_resumes_a_stuck_action(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    orchestrator: MagicMock,
    status: AgentActionStatusEnum,
) -> None:
    loaded_action.status = status
    if status is AgentActionStatusEnum.FAILED:
        loaded_action.result = {"error": "not_sent", "send_outcome": "not_sent"}
    repository.get.side_effect = [loaded_action, loaded_action]

    result = await service.retry(
        approval=_approval(ApprovalDecisionEnum.EDIT, {"subject": "New"}), roles=ROLES
    )

    assert result.status is HitlResumeStatusEnum.COMPLETED
    assert orchestrator.run_approved_tool.await_args.kwargs["parameters"]["subject"] == "New"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [AgentActionStatusEnum.COMPLETED, AgentActionStatusEnum.REJECTED],
)
async def test_retry_refuses_a_finished_resume(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    orchestrator: MagicMock,
    status: AgentActionStatusEnum,
) -> None:
    loaded_action.status = status
    repository.get.side_effect = [loaded_action]

    loaded_action.result = {"tool_result": SENT.to_dict(), "send_outcome": "sent"}

    with pytest.raises(ApprovalResumeNotAllowedError):
        await service.retry(approval=_approval(), roles=ROLES)

    orchestrator.run_approved_tool.assert_not_awaited()
    orchestrator.resume.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_refuses_an_undecided_approval(
    service: HitlResumeService, repository: MagicMock
) -> None:
    with pytest.raises(ApprovalResumeNotAllowedError):
        await service.retry(approval=_approval(None), roles=ROLES)

    repository.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_permission_is_rechecked_before_a_fresh_call(
    service: HitlResumeService, authorization: MagicMock
) -> None:
    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    authorization.authorize_action.assert_awaited_once_with(
        user_id="user-1",
        action="action-dto",
    )


@pytest.mark.asyncio
async def test_a_user_no_longer_permitted_is_not_sent_for(
    service: HitlResumeService,
    orchestrator: MagicMock,
    authorization: MagicMock,
    loaded_action: _Action,
) -> None:
    authorization.authorize_action.return_value = SimpleNamespace(
        is_allowed=False, reason="Action is not authorized."
    )

    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    orchestrator.run_approved_tool.assert_not_awaited()
    tool_result = orchestrator.resume.await_args.kwargs["tool_result"]
    assert tool_result.success is False
    assert tool_result.execution_metadata["error_type"] == "PermissionDenied"
    # Stored, so a retry doesn't decide it again.
    assert loaded_action.result["tool_result"]["success"] is False


@pytest.mark.asyncio
async def test_a_stored_result_is_not_rechecked(
    service: HitlResumeService, authorization: MagicMock, loaded_action: _Action
) -> None:
    loaded_action.result = {"tool_result": SENT.to_dict(), "approval_id": APPROVAL_ID}

    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    authorization.authorize_action.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_rejection_is_not_authorized_at_all(
    service: HitlResumeService, authorization: MagicMock
) -> None:
    await _resume(service, ApprovalDecisionEnum.REJECT)

    authorization.authorize_action.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_resume_that_loses_the_claim_runs_nothing(
    service: HitlResumeService,
    repository: MagicMock,
    orchestrator: MagicMock,
    refetched_action: SimpleNamespace,
) -> None:
    """Another request holds the action: no send, no graph resume."""

    repository.claim_resume.return_value = None
    repository.get.side_effect = [refetched_action]

    result = await _resume_result(service)

    assert result == HitlResumeResult(
        status=HitlResumeStatusEnum.IN_PROGRESS,
        send_outcome=SendOutcomeEnum.SENDING,
        claimed=False,
    )
    orchestrator.run_approved_tool.assert_not_awaited()
    orchestrator.resume.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "stored", "refusal"),
    [
        (AgentActionStatusEnum.EXECUTING, None, ApprovalResumeInProgressError),
        # The other request has finished in the meantime.
        (AgentActionStatusEnum.COMPLETED, "sent", ApprovalResumeNotAllowedError),
        (AgentActionStatusEnum.COMPLETED, "unknown", ApprovalOutcomeUnknownError),
        # It failed again: this one may be retried, but did nothing.
        (AgentActionStatusEnum.FAILED, "not_sent", ApprovalResumeInProgressError),
    ],
)
async def test_a_retry_that_loses_the_claim_is_refused(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    refetched_action: SimpleNamespace,
    orchestrator: MagicMock,
    status: AgentActionStatusEnum,
    stored: str | None,
    refusal: type[ApprovalError],
) -> None:
    refetched_action.status = status
    refetched_action.result = {"send_outcome": stored} if stored else None
    if status is AgentActionStatusEnum.COMPLETED:
        refetched_action.result["tool_result"] = SENT.to_dict()
    repository.claim_resume.return_value = None

    with pytest.raises(refusal):
        await service.retry(approval=_approval(), roles=ROLES)

    orchestrator.run_approved_tool.assert_not_awaited()


def _stuck(action: _Action) -> None:
    """Claimed long ago by a worker that stopped: stale, no stored result."""

    action.status = AgentActionStatusEnum.EXECUTING
    action.updated_at = datetime.now(UTC) - timedelta(hours=1)


def _recent(action: _Action) -> None:
    action.status = AgentActionStatusEnum.EXECUTING


def _stored(outcome: str, status: AgentActionStatusEnum) -> Callable[[_Action], None]:
    def apply(action: _Action) -> None:
        action.status = status
        action.result = {"tool_result": _failed().to_dict(), "send_outcome": outcome}

    return apply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prepare", "refusal", "code"),
    [
        (_stuck, ApprovalOutcomeUnknownError, "APPROVAL_OUTCOME_UNKNOWN"),
        (
            _stored("unknown", AgentActionStatusEnum.FAILED),
            ApprovalOutcomeUnknownError,
            "APPROVAL_OUTCOME_UNKNOWN",
        ),
        (
            _stored("unknown", AgentActionStatusEnum.COMPLETED),
            ApprovalOutcomeUnknownError,
            "APPROVAL_OUTCOME_UNKNOWN",
        ),
        (_recent, ApprovalResumeInProgressError, "APPROVAL_RESUME_IN_PROGRESS"),
        (
            _stored("sent", AgentActionStatusEnum.EXECUTING),
            ApprovalResumeInProgressError,
            "APPROVAL_RESUME_IN_PROGRESS",
        ),
        (
            _stored("refused", AgentActionStatusEnum.COMPLETED),
            ApprovalResumeNotAllowedError,
            "APPROVAL_RESUME_NOT_ALLOWED",
        ),
    ],
)
async def test_a_refused_retry_says_why_and_claims_nothing(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    orchestrator: MagicMock,
    prepare: Callable[[_Action], None],
    refusal: type[ApprovalError],
    code: str,
) -> None:
    prepare(loaded_action)

    with pytest.raises(refusal) as raised:
        await service.retry(approval=_approval(), roles=ROLES)

    assert (raised.value.status_code, raised.value.error_code) == (409, code)
    repository.claim_resume.assert_not_awaited()
    orchestrator.run_approved_tool.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("decided_ago", "allowed"),
    [(timedelta(hours=23, minutes=59), True), (timedelta(hours=24, seconds=1), False)],
)
async def test_an_unsent_message_can_be_sent_for_24_hours_after_the_decision(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    orchestrator: MagicMock,
    decided_ago: timedelta,
    allowed: bool,
) -> None:
    loaded_action.status = AgentActionStatusEnum.FAILED
    loaded_action.result = {"error": "not_sent", "send_outcome": "not_sent"}
    repository.get.side_effect = repeat(loaded_action)
    approval = _approval(decided_ago=decided_ago)

    if allowed:
        result = await service.retry(approval=approval, roles=ROLES)
        assert result.send_outcome is SendOutcomeEnum.SENT
        # The claim checks the limit again, in the database.
        limit = repository.claim_resume.await_args.kwargs["decided_after"]
        assert abs(datetime.now(UTC) - timedelta(hours=24) - limit) < timedelta(seconds=5)
    else:
        with pytest.raises(ApprovalSendExpiredError) as raised:
            await service.retry(approval=approval, roles=ROLES)
        assert (raised.value.status_code, raised.value.error_code) == (409, "APPROVAL_SEND_EXPIRED")
        orchestrator.run_approved_tool.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("decision", "stored"),
    [
        # The outcome was stored: reused, nothing is sent again.
        (ApprovalDecisionEnum.APPROVE, True),
        # A rejection sends nothing.
        (ApprovalDecisionEnum.REJECT, False),
    ],
)
async def test_a_conversation_with_nothing_left_to_send_can_be_finished_any_time(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    orchestrator: MagicMock,
    decision: ApprovalDecisionEnum,
    stored: bool,
) -> None:
    _stuck(loaded_action)
    if stored:
        loaded_action.result = {"tool_result": SENT.to_dict(), "send_outcome": "sent"}
    repository.get.side_effect = [loaded_action, loaded_action]

    result = await service.retry(
        approval=_approval(decision, decided_ago=timedelta(days=30)), roles=ROLES
    )

    assert result.status is HitlResumeStatusEnum.COMPLETED
    assert repository.claim_resume.await_args.kwargs["stale_before"] is not None
    orchestrator.run_approved_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_retry_uses_the_row_as_it_is_after_the_claim(
    service: HitlResumeService,
    repository: MagicMock,
    loaded_action: _Action,
    orchestrator: MagicMock,
) -> None:
    """Another request sent it, and then failed, after this one first looked."""

    sent_meanwhile = _Action({"rolled_back": False})
    sent_meanwhile.result = {"tool_result": SENT.to_dict(), "send_outcome": "sent"}
    repository.get.side_effect = [loaded_action, sent_meanwhile]

    assert (await service.retry(approval=_approval(), roles=ROLES)).send_outcome is (
        SendOutcomeEnum.SENT
    )

    assert repository.get.await_args.kwargs == {"fresh": True}
    orchestrator.run_approved_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_decision_never_takes_over_a_stale_claim(
    service: HitlResumeService, repository: MagicMock
) -> None:
    await _resume(service)

    assert repository.claim_resume.await_args.kwargs["stale_before"] is None


def _quota(daily_used: int, daily_limit: int) -> QuotaStatus:
    resets = datetime(2026, 1, 8, tzinfo=UTC)
    return QuotaStatus(
        daily=QuotaWindowStatus(
            window="daily", used=daily_used, limit=daily_limit, resets_at=resets
        ),
        weekly=QuotaWindowStatus(window="weekly", used=daily_used, limit=None, resets_at=resets),
    )


@pytest.mark.asyncio
async def test_a_resumed_turn_warns_from_the_read_before_it_plus_its_own_tokens(
    service: HitlResumeService,
    token_quota: MagicMock,
    loaded_action: _Action,
) -> None:
    """The read is 9,000 of 12,000; the resumed run spends 1,500 at Groq: 87.5%."""

    token_quota.read.return_value = _quota(9_000, 12_000)

    result = await _resume_result(service)

    assert result.status is HitlResumeStatusEnum.COMPLETED
    token_quota.read.assert_awaited_once_with(user_id=str(loaded_action.user_id), roles=ROLES)
    assert result.usage_warning is not None
    assert (result.usage_warning.window, result.usage_warning.used) == ("daily", 10_500)


@pytest.mark.asyncio
async def test_a_resumed_turn_below_80_percent_or_without_a_read_has_no_warning(
    service: HitlResumeService,
    token_quota: MagicMock,
    loaded_action: _Action,
) -> None:
    token_quota.read.return_value = _quota(1_000, 12_000)
    assert (await _resume_result(service)).usage_warning is None


@pytest.mark.asyncio
async def test_a_failed_resume_has_no_warning(
    service: HitlResumeService,
    orchestrator: MagicMock,
    token_quota: MagicMock,
    loaded_action: _Action,
    refetched_action: _Action,
) -> None:
    token_quota.read.return_value = _quota(11_000, 12_000)
    orchestrator.resume.side_effect = _spending(error=RuntimeError("resume failed"))

    result = await _resume_result(service)

    assert result.status is HitlResumeStatusEnum.FAILED
    assert result.usage_warning is None


@pytest.mark.asyncio
async def test_a_resume_never_checks_the_quota(
    service: HitlResumeService,
    token_quota: MagicMock,
    loaded_action: _Action,
) -> None:
    """A user over the limit still gets their resumed turn (and a warning)."""

    token_quota.read.return_value = _quota(12_000, 12_000)

    result = await _resume_result(service)

    assert result.status is HitlResumeStatusEnum.COMPLETED
    token_quota.check.assert_not_called()
    assert result.usage_warning is not None


def _unreported(orchestrator: MagicMock) -> None:
    answer = SimpleNamespace(
        content="done", approval=None, metadata=ResponseMetadata(), reported_calls=()
    )
    orchestrator.resume = AsyncMock(return_value=answer)


@pytest.mark.parametrize(
    ("stored", "content"),
    [
        ("sent", 'Your email "S" was sent.\n\ndone'),
        ("unknown", 'Your email "S" may have been sent. Please check before trying again.\n\ndone'),
        ("refused", "done"),
    ],
)
async def test_an_answer_that_leaves_the_send_out_is_told_by_its_stored_outcome(
    service: HitlResumeService,
    orchestrator: MagicMock,
    loaded_action: _Action,
    stored: str,
    content: str,
) -> None:
    _unreported(orchestrator)
    loaded_action.result = {"tool_result": SENT.to_dict(), "send_outcome": stored}

    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED

    saved = service._message_service.create.await_args.kwargs
    assert saved["content"] == content
    assert saved["metadata"].get("send_reported", False) is (content != "done")
    assert loaded_action.result["content"] == content


async def test_a_send_an_earlier_try_told_of_is_not_told_again(
    service: HitlResumeService, orchestrator: MagicMock, loaded_action: _Action
) -> None:
    _unreported(orchestrator)
    loaded_action.result = {
        "tool_result": SENT.to_dict(),
        "send_outcome": "sent",
        "send_reported": True,
    }

    assert await _resume(service) is HitlResumeStatusEnum.COMPLETED
    assert service._message_service.create.await_args.kwargs["content"] == "done"
