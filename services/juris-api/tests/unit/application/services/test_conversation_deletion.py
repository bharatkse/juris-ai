"""Which approvals a delete cancels. The whole delete: tests/e2e/test_conversation_deletion.py."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from application.services.conversation_deletion import (
    ConversationDeletions,
    UnconfirmedSend,
    cancel_unsent,
)
from core.enums import AgentActionStatusEnum as Action
from core.enums import ApprovalDecisionEnum as Decision
from core.enums import ApprovalStatusEnum as Status
from core.enums import SendOutcomeEnum as Send


def _stored(outcome: str) -> dict[str, Any]:
    if outcome == "not_sent":
        return {"send_outcome": outcome}
    return {"tool_result": {"success": outcome == "sent"}, "send_outcome": outcome}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "decision", "action", "result", "age", "cancelled", "unconfirmed"),
    [
        (Status.WAITING, None, Action.PENDING_APPROVAL, None, 0, True, None),
        (Status.APPROVED, Decision.APPROVE, Action.PENDING_APPROVAL, None, 0, True, None),
        (Status.EDITED, Decision.EDIT, Action.PENDING_APPROVAL, None, 0, True, None),
        (Status.APPROVED, Decision.APPROVE, Action.FAILED, "not_sent", 0, True, None),
        # Nothing recorded: nobody knows, so it isn't called unsent.
        (Status.APPROVED, Decision.APPROVE, Action.FAILED, None, 0, False, Send.UNKNOWN),
        (Status.APPROVED, Decision.APPROVE, Action.EXECUTING, None, 0, False, Send.SENDING),
        (Status.APPROVED, Decision.APPROVE, Action.EXECUTING, None, 3600, False, Send.UNKNOWN),
        (Status.APPROVED, Decision.APPROVE, Action.COMPLETED, "unknown", 0, False, Send.UNKNOWN),
        (Status.APPROVED, Decision.APPROVE, Action.COMPLETED, "sent", 0, False, None),
        (Status.REJECTED, Decision.REJECT, Action.REJECTED, None, 0, False, None),
        (Status.EXPIRED, None, Action.PENDING_APPROVAL, None, 0, False, None),
        (Status.CANCELLED, None, Action.EXPIRED, None, 0, False, None),
    ],
)
async def test_what_was_not_sent_is_cancelled_and_what_may_be_out_is_reported(
    status: Status,
    decision: Decision | None,
    action: Action,
    result: str | None,
    age: int,
    cancelled: bool,
    unconfirmed: Send | None,
) -> None:
    now = datetime.now(UTC)
    approval = SimpleNamespace(
        id="appr-1", status=status, decision_type=decision, decided_at=now if decision else None
    )
    row = SimpleNamespace(
        status=action,
        result=_stored(result) if result else None,
        updated_at=now - timedelta(seconds=age),
        tool_name="email_send",
    )
    with patch("application.services.conversation_deletion.ApprovalRepository") as repository:
        repository.return_value.list_for_conversation = AsyncMock(return_value=[(approval, row)])
        found = await cancel_unsent(session=AsyncMock(), conversation_id="conv-1")

    if cancelled:
        assert (approval.status, row.status) == (Status.CANCELLED, Action.EXPIRED)
    else:
        assert (approval.status, row.status) == (status, action)
    assert found == ([UnconfirmedSend("appr-1", "email_send", unconfirmed)] if unconfirmed else [])


@pytest.mark.asyncio
async def test_a_delete_stops_the_runs_here_and_tells_the_other_processes() -> None:
    session, runs, wake = AsyncMock(), MagicMock(), MagicMock()
    session.__aenter__.return_value = session
    deletions = ConversationDeletions(session_factory=lambda: session, runs=runs, wake_cleanup=wake)

    await deletions.announce("conv-1")

    runs.cancel.assert_called_once_with("conv-1")
    wake.assert_called_once_with()
    assert session.execute.await_args.args[1] == {"channel": "conversation_deleted", "id": "conv-1"}
    session.commit.assert_awaited_once_with()

    deletions.on_notify("conv-2")
    deletions.on_notify(None)  # reconnected: nothing in particular
    assert [c.args for c in runs.cancel.call_args_list] == [("conv-1",), ("conv-2",)]
