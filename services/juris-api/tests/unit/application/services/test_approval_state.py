"""
What a card shows, for every combination the approval and action rows can be
in. SQL-side counterparts: tests/e2e/test_approval_states.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.approval_state import (
    ApprovalStateService,
    ApprovalTimeLimits,
    approval_state,
)
from config.settings import get_settings
from core.dto.approval import ApprovalStateDTO
from core.enums import AgentActionStatusEnum as Action
from core.enums import ApprovalDecisionEnum as Decision
from core.enums import ApprovalStatusEnum as Status
from core.enums import HitlResumeStatusEnum as Resume
from core.enums import NotSentReasonEnum as Reason
from core.enums import SendOutcomeEnum as Send

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
SENDING = timedelta(seconds=80)  # 60 s call, 5 s tool list, 5 s overhead, 10 s margin
STALE = timedelta(seconds=600)
WINDOW = timedelta(hours=24)
MOMENT = timedelta(seconds=1)


def _state(
    status: Action,
    result: dict[str, Any] | None = None,
    *,
    decision: Decision | None = Decision.APPROVE,
    updated_ago: timedelta = timedelta(0),
    decided_ago: timedelta = timedelta(minutes=5),
    approval_status: Status = Status.APPROVED,
) -> ApprovalStateDTO:
    return approval_state(
        status=approval_status,
        decision_type=decision,
        decided_at=NOW - decided_ago if decision else None,
        action=SimpleNamespace(status=status, result=result, updated_at=NOW - updated_ago),  # type: ignore[arg-type]
        limits=ApprovalTimeLimits.at(NOW),
    )


def _shown(state: ApprovalStateDTO) -> tuple[Resume | None, Send | None, bool]:
    return state.resume_status, state.send_outcome, state.can_retry


def _stored(outcome: str) -> dict[str, Any]:
    return {"tool_result": {"success": outcome == "sent"}, "send_outcome": outcome}


def test_the_sending_limit_comes_from_the_configured_timeouts() -> None:
    settings = get_settings().mcp_gateway

    assert settings.approved_send_limit_s == settings.MCP_GATEWAY_TIMEOUT_S + 10
    assert settings.sending_shown_s == SENDING.total_seconds()


@pytest.mark.parametrize("status", [Status.WAITING, Status.EXPIRED])
def test_an_undecided_approval_has_no_outcome(status: Status) -> None:
    state = _state(Action.PENDING_APPROVAL, decision=None, approval_status=status)

    assert state == ApprovalStateDTO(status=status)


@pytest.mark.parametrize(
    ("status", "result", "updated_ago", "expected"),
    [
        (Action.COMPLETED, _stored("sent"), MOMENT, (Resume.COMPLETED, Send.SENT, False)),
        (Action.FAILED, _stored("sent"), MOMENT, (Resume.FAILED, Send.SENT, True)),
        # Sent, and the conversation is going on.
        (Action.EXECUTING, _stored("sent"), MOMENT, (Resume.IN_PROGRESS, Send.SENT, False)),
        (Action.EXECUTING, _stored("sent"), STALE + MOMENT, (Resume.FAILED, Send.SENT, True)),
        (Action.COMPLETED, _stored("refused"), MOMENT, (Resume.COMPLETED, Send.REFUSED, False)),
        (Action.FAILED, _stored("refused"), MOMENT, (Resume.FAILED, Send.REFUSED, True)),
        (Action.COMPLETED, _stored("unknown"), MOMENT, (Resume.COMPLETED, Send.UNKNOWN, False)),
        (Action.FAILED, _stored("unknown"), MOMENT, (Resume.FAILED, Send.UNKNOWN, False)),
        (Action.EXECUTING, _stored("unknown"), MOMENT, (Resume.IN_PROGRESS, Send.UNKNOWN, False)),
        (Action.FAILED, {"send_outcome": "not_sent"}, MOMENT, (Resume.FAILED, Send.NOT_SENT, True)),
        # Stopped between the decision and the claim.
        (Action.PENDING_APPROVAL, None, MOMENT, (Resume.FAILED, Send.NOT_SENT, True)),
        # Claimed, no result: sending until the limit, then nobody knows.
        (Action.EXECUTING, None, SENDING - MOMENT, (Resume.IN_PROGRESS, Send.SENDING, False)),
        (Action.EXECUTING, None, SENDING + MOMENT, (Resume.FAILED, Send.UNKNOWN, False)),
        # A retry of a send that had not been sent.
        (
            Action.EXECUTING,
            {"error": "not_sent", "send_outcome": "not_sent"},
            MOMENT,
            (Resume.IN_PROGRESS, Send.SENDING, False),
        ),
        (
            Action.EXECUTING,
            {"error": "not_sent", "send_outcome": "not_sent"},
            SENDING + MOMENT,
            (Resume.FAILED, Send.UNKNOWN, False),
        ),
    ],
)
def test_states_of_an_approved_send(
    status: Action,
    result: dict[str, Any] | None,
    updated_ago: timedelta,
    expected: tuple[Resume, Send, bool],
) -> None:
    assert _shown(_state(status, result, updated_ago=updated_ago)) == expected


@pytest.mark.parametrize(
    ("status", "updated_ago", "expected"),
    [
        (Action.REJECTED, MOMENT, (Resume.COMPLETED, None, False)),
        (Action.FAILED, MOMENT, (Resume.FAILED, None, True)),
        (Action.PENDING_APPROVAL, MOMENT, (Resume.FAILED, None, True)),
        (Action.EXECUTING, MOMENT, (Resume.IN_PROGRESS, None, False)),
        (Action.EXECUTING, STALE + MOMENT, (Resume.FAILED, None, True)),
    ],
)
def test_a_rejection_sends_nothing(
    status: Action, updated_ago: timedelta, expected: tuple[Resume, None, bool]
) -> None:
    state = _state(
        status,
        decision=Decision.REJECT,
        approval_status=Status.REJECTED,
        updated_ago=updated_ago,
        decided_ago=timedelta(days=30),
    )

    assert _shown(state) == expected


@pytest.mark.parametrize(
    ("decided_ago", "can_retry"), [(WINDOW - MOMENT, True), (WINDOW + MOMENT, False)]
)
@pytest.mark.parametrize(
    ("status", "result"),
    [(Action.FAILED, {"send_outcome": "not_sent"}), (Action.PENDING_APPROVAL, None)],
)
def test_an_unsent_message_can_be_retried_for_24_hours(
    status: Action, result: dict[str, Any] | None, decided_ago: timedelta, can_retry: bool
) -> None:
    state = _state(status, result, decided_ago=decided_ago)

    assert _shown(state) == (Resume.FAILED, Send.NOT_SENT, can_retry)


def test_finishing_a_conversation_has_no_time_limit() -> None:
    assert _state(Action.FAILED, _stored("sent"), decided_ago=timedelta(days=30)).can_retry


def _old(success: bool, content: str = "", error_type: str | None = None) -> dict[str, Any]:
    """As stored before send_outcome was."""

    return {
        "tool_result": {
            "success": success,
            "content": content,
            "execution_metadata": {"error_type": error_type} if error_type else {},
        }
    }


@pytest.mark.parametrize(
    ("status", "result", "outcome"),
    [
        (Action.COMPLETED, _old(True, "Message sent: id 42."), Send.SENT),
        (Action.COMPLETED, _old(True, "Email send failed."), Send.UNKNOWN),
        (Action.COMPLETED, _old(True, "Slack post failed."), Send.UNKNOWN),
        (Action.COMPLETED, _old(False, error_type="PermissionDenied"), Send.REFUSED),
        (Action.COMPLETED, _old(False, error_type="PermissionError"), Send.REFUSED),
        (Action.COMPLETED, _old(False, error_type="InvalidParameters"), Send.REFUSED),
        (Action.COMPLETED, _old(False, error_type="MCPToolCallError"), Send.UNKNOWN),
        (Action.COMPLETED, _old(False, error_type="MCPConnectionError"), Send.UNKNOWN),
        (Action.COMPLETED, _old(False), Send.UNKNOWN),
        # The old code could mark a send FAILED that had gone out.
        (Action.FAILED, {"error": "OperationalError"}, Send.UNKNOWN),
        (Action.COMPLETED, None, Send.UNKNOWN),
        (Action.EXECUTING, None, Send.UNKNOWN),
    ],
)
def test_old_rows_are_unknown_unless_they_prove_more(
    status: Action, result: dict[str, Any] | None, outcome: Send
) -> None:
    state = _state(status, result, updated_ago=timedelta(days=60), decided_ago=timedelta(days=60))

    assert state.send_outcome is outcome


@pytest.mark.parametrize(
    ("decided_at", "outcome"),
    [
        (datetime(2026, 9, 29, tzinfo=UTC), Send.UNKNOWN),
        (datetime(2026, 10, 1, tzinfo=UTC), Send.NOT_SENT),
    ],
)
def test_a_pending_action_proves_nothing_from_before_actions_were_claimed(
    decided_at: datetime, outcome: Send
) -> None:
    state = _state(Action.PENDING_APPROVAL, decided_ago=NOW - decided_at)

    assert _shown(state) == (Resume.FAILED, outcome, False)


def test_the_old_failure_texts_count_only_without_a_stored_outcome() -> None:
    result = {**_old(True, "Email send failed."), "send_outcome": "sent"}

    assert _state(Action.COMPLETED, result).send_outcome is Send.SENT


async def test_without_approvals_nothing_is_read() -> None:
    repository = MagicMock(list_with_actions=AsyncMock())

    assert (
        await ApprovalStateService(repository=repository).for_user(
            approval_ids=[], user_id="user-1"
        )
        == {}
    )
    repository.list_with_actions.assert_not_awaited()


@pytest.mark.parametrize("decision", [Decision.APPROVE, Decision.EDIT])
def test_a_message_cancelled_with_its_conversation_was_not_sent_and_has_no_retry(
    decision: Decision,
) -> None:
    state = _state(Action.EXPIRED, decision=decision, approval_status=Status.CANCELLED)

    assert (state.status, state.send_outcome, state.can_retry) == (
        Status.CANCELLED,
        Send.NOT_SENT,
        False,
    )


# --- From the user's own Gmail ----------------------------------------------------

ASKED = {"send_outcome": "needs_confirmation"}


@pytest.mark.parametrize(
    ("decided_ago", "outcome"),
    [(WINDOW - MOMENT, Send.NEEDS_CONFIRMATION), (WINDOW, Send.NOT_SENT)],
)
def test_googles_question_is_open_for_as_long_as_a_send_may_start(
    decided_ago: timedelta, outcome: Send
) -> None:
    state = _state(Action.EXECUTING, ASKED, decided_ago=decided_ago, updated_ago=decided_ago)
    assert state.send_outcome is outcome
    assert (state.can_retry, state.can_renew) == (False, False)
    assert (state.not_sent_reason is Reason.CONFIRMATION_EXPIRED) is (outcome is Send.NOT_SENT)


@pytest.mark.parametrize("reason", list(Reason))
def test_only_a_connection_that_ended_or_changed_needs_a_new_approval(reason: Reason) -> None:
    state = _state(Action.FAILED, {"send_outcome": "not_sent", "not_sent_reason": reason.value})
    renewable = reason in (Reason.CONNECTION_ENDED, Reason.CONNECTION_CHANGED)
    assert (state.can_renew, state.can_retry) == (renewable, not renewable)


@pytest.mark.parametrize(
    ("status", "connection", "decided_ago", "can_ask"),
    [
        (Action.EXECUTING, "c1", MOMENT + SENDING, True),
        (Action.EXECUTING, None, MOMENT + SENDING, False),
        (Action.EXECUTING, "c1", WINDOW, False),
        # Cancelled after a restore.
        (Action.FAILED, "c1", MOMENT + SENDING, False),
    ],
)
def test_the_gateway_is_asked_only_about_a_send_it_still_knows(
    status: Action, connection: str | None, decided_ago: timedelta, can_ask: bool
) -> None:
    state = approval_state(
        status=Status.APPROVED,
        decision_type=Decision.APPROVE,
        decided_at=NOW - decided_ago,
        action=SimpleNamespace(status=status, result=None, updated_at=NOW - decided_ago),  # type: ignore[arg-type]
        limits=ApprovalTimeLimits.at(NOW),
        connection_id=connection,
    )
    assert (state.send_outcome, state.can_retry) == (Send.UNKNOWN, can_ask)


def test_a_replaced_approval_can_do_nothing() -> None:
    state = _state(Action.PENDING_APPROVAL, approval_status=Status.CANCELLED)
    assert _shown(state) == (Resume.FAILED, Send.NOT_SENT, False)
    assert state.can_renew is False
