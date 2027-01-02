"""
What a user is shown about an approval, worked out from its approval and
agent_actions rows whenever it is read. It is not saved anywhere, so a send
that finishes late, or a server that stopped, needs no clean-up.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from config.settings import get_settings
from core.constants import (
    NOT_SENT_REASON_KEY,
    RETRY_AT_KEY,
    SEND_OUTCOME_KEY,
    TOOL_RESULT_KEY,
)
from core.dto.approval import ApprovalStateDTO
from core.enums import (
    NEEDS_NEW_APPROVAL,
    AgentActionStatusEnum,
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    NotSentReasonEnum,
    SendOutcomeEnum,
)

if TYPE_CHECKING:
    from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
    from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository

# Since #83 (2026-09-30) an action is moved to EXECUTING, and that committed,
# before its call is made. An approved action still PENDING_APPROVAL was
# therefore not sent, but for an older decision that proves nothing.
_CLAIMED_BEFORE_SENDING_SINCE = datetime(2026, 10, 1, tzinfo=UTC)

# Rows written before SEND_OUTCOME_KEY only. The send tools used to return
# these texts as a success when the server answered with an error.
_OLD_FAILURE_TEXTS = frozenset({"Email send failed.", "Slack post failed."})

# Same rows: errors raised before the call was made.
_OLD_REFUSALS = frozenset(
    {"PermissionDenied", "PermissionError", "InvalidParameters", "ToolNotCallable"}
)


@dataclass(frozen=True, slots=True)
class ApprovalTimeLimits:
    """The moments that decide a state, for one ``now``."""

    # A send approved before this may no longer start.
    send_decided_after: datetime
    # An unfinished send claimed before this is not "sending" any more.
    sending_since: datetime
    # An unfinished resume without progress since this has stopped.
    stale_before: datetime

    @classmethod
    def at(cls, now: datetime) -> ApprovalTimeLimits:
        settings = get_settings()
        policy = settings.agent_policy
        return cls(
            send_decided_after=now - timedelta(hours=policy.HITL_SEND_WINDOW_HOURS),
            sending_since=now - timedelta(seconds=settings.mcp_gateway.sending_shown_s),
            stale_before=now - timedelta(seconds=policy.HITL_RESUME_STALE_SECONDS),
        )


def can_retry(
    *,
    resume_status: HitlResumeStatusEnum | None,
    send_outcome: SendOutcomeEnum | None,
    decided_at: datetime | None,
    limits: ApprovalTimeLimits,
) -> bool:
    """
    Whether a retry has something it may do by itself: finish a conversation that broke,
    which sends nothing, or make a send that is proven not to have started and
    was approved recently enough.
    """

    if resume_status is not HitlResumeStatusEnum.FAILED:
        return False
    if send_outcome is SendOutcomeEnum.NOT_SENT:
        return decided_at is not None and decided_at > limits.send_decided_after
    return send_outcome not in (SendOutcomeEnum.UNKNOWN, SendOutcomeEnum.SENDING)


def approval_state(
    *,
    status: ApprovalStatusEnum,
    decision_type: ApprovalDecisionEnum | None,
    decided_at: datetime | None,
    action: AgentAction,
    limits: ApprovalTimeLimits,
    connection_id: str | None = None,
) -> ApprovalStateDTO:
    """``connection_id``: of the user's own account the message goes out from."""

    if decision_type is None:
        return ApprovalStateDTO(status=status)
    # Only what is proven unsent is ever cancelled. Its action may belong to a
    # newer approval by now.
    if status is ApprovalStatusEnum.CANCELLED:
        return ApprovalStateDTO(
            status=status,
            resume_status=HitlResumeStatusEnum.FAILED,
            send_outcome=(
                None if decision_type is ApprovalDecisionEnum.REJECT else SendOutcomeEnum.NOT_SENT
            ),
        )

    send_outcome = (
        None
        if decision_type is ApprovalDecisionEnum.REJECT
        else send_outcome_of(action=action, decided_at=decided_at, limits=limits)
    )

    # Still running: sending, or going on after a stored result or a rejection.
    has_outcome = decision_type is ApprovalDecisionEnum.REJECT or TOOL_RESULT_KEY in (
        action.result or {}
    )

    if action.status in (AgentActionStatusEnum.COMPLETED, AgentActionStatusEnum.REJECTED):
        resume_status = HitlResumeStatusEnum.COMPLETED
    elif send_outcome is SendOutcomeEnum.NEEDS_CONFIRMATION:
        resume_status = HitlResumeStatusEnum.NOT_RESUMED
    elif send_outcome is SendOutcomeEnum.SENDING or (
        has_outcome
        and action.status is AgentActionStatusEnum.EXECUTING
        and action.updated_at >= limits.stale_before
    ):
        resume_status = HitlResumeStatusEnum.IN_PROGRESS
    else:
        resume_status = HitlResumeStatusEnum.FAILED

    details = (
        not_sent_details(action.result)
        if send_outcome
        in (
            SendOutcomeEnum.NOT_SENT,
            SendOutcomeEnum.NEEDS_CONFIRMATION,
            SendOutcomeEnum.REFUSED,
        )
        else {}
    )
    if send_outcome is SendOutcomeEnum.NOT_SENT and _was_asked(action):
        details = {"not_sent_reason": NotSentReasonEnum.CONFIRMATION_EXPIRED}
    renewable = (
        action.status is AgentActionStatusEnum.FAILED
        and details.get("not_sent_reason") in NEEDS_NEW_APPROVAL
    )
    return ApprovalStateDTO(
        status=status,
        resume_status=resume_status,
        send_outcome=send_outcome,
        can_retry=action.status is not AgentActionStatusEnum.EXPIRED
        and not renewable
        and (
            can_retry(
                resume_status=resume_status,
                send_outcome=send_outcome,
                decided_at=decided_at,
                limits=limits,
            )
            or can_ask_gateway(
                action=action,
                send_outcome=send_outcome,
                connection_id=connection_id,
                decided_at=decided_at,
                limits=limits,
            )
        ),
        can_renew=renewable,
        from_own_account=connection_id is not None,
        **details,
    )


def can_ask_gateway(
    *,
    action: AgentAction,
    send_outcome: SendOutcomeEnum | None,
    connection_id: str | None,
    decided_at: datetime | None,
    limits: ApprovalTimeLimits,
) -> bool:
    """
    Whether the MCP gateway may still know how an unconfirmed send ended: only
    for one from the user's own account, whose claim it keeps. Not for one
    cancelled after a restore (FAILED), which the gateway's own backup can be
    wrong about, and not for longer than it keeps claims.
    """

    return (
        send_outcome is SendOutcomeEnum.UNKNOWN
        and connection_id is not None
        and action.status is AgentActionStatusEnum.EXECUTING
        and TOOL_RESULT_KEY not in (action.result or {})
        and decided_at is not None
        and decided_at > limits.send_decided_after
    )


def _was_asked(action: AgentAction) -> bool:
    recorded = (action.result or {}).get(SEND_OUTCOME_KEY)
    return recorded == SendOutcomeEnum.NEEDS_CONFIRMATION


def not_sent_details(result: Mapping[str, Any] | None) -> dict[str, Any]:
    """ApprovalStateDTO's not_sent_reason and retry_at, as the refusal stored them."""

    stored = result or {}
    reason, retry_at = stored.get(NOT_SENT_REASON_KEY), stored.get(RETRY_AT_KEY)
    return {
        "not_sent_reason": NotSentReasonEnum(reason) if reason else None,
        "retry_at": datetime.fromisoformat(retry_at) if retry_at else None,
    }


def send_outcome_of(
    *,
    action: AgentAction,
    decided_at: datetime | None,
    limits: ApprovalTimeLimits,
) -> SendOutcomeEnum:
    """What the stored action proves about its approved call."""

    result: Mapping[str, Any] = action.result or {}
    recorded = result.get(SEND_OUTCOME_KEY)
    stored = result.get(TOOL_RESULT_KEY)
    if stored is not None:
        return SendOutcomeEnum(recorded) if recorded is not None else _old_outcome(stored)

    # Cancelled with its conversation, before anything was sent.
    if action.status is AgentActionStatusEnum.EXPIRED:
        return SendOutcomeEnum.NOT_SENT

    # Before looking at "not_sent", which an earlier attempt may have left.
    if action.status is AgentActionStatusEnum.EXECUTING and _was_asked(action):
        # An answer that is given is saved first, so without one nothing was sent.
        return (
            SendOutcomeEnum.NEEDS_CONFIRMATION
            if decided_at is not None and decided_at > limits.send_decided_after
            else SendOutcomeEnum.NOT_SENT
        )

    if action.status is AgentActionStatusEnum.EXECUTING:
        return (
            SendOutcomeEnum.SENDING
            if action.updated_at >= limits.sending_since
            else SendOutcomeEnum.UNKNOWN
        )

    if action.status is AgentActionStatusEnum.FAILED and recorded == SendOutcomeEnum.NOT_SENT:
        return SendOutcomeEnum.NOT_SENT

    if (
        action.status is AgentActionStatusEnum.PENDING_APPROVAL
        and decided_at is not None
        and decided_at >= _CLAIMED_BEFORE_SENDING_SINCE
    ):
        return SendOutcomeEnum.NOT_SENT

    return SendOutcomeEnum.UNKNOWN


def _old_outcome(tool_result: Mapping[str, Any]) -> SendOutcomeEnum:
    """From a result stored before its outcome was stored with it."""

    if tool_result.get("success"):
        return (
            SendOutcomeEnum.UNKNOWN
            if tool_result.get("content") in _OLD_FAILURE_TEXTS
            else SendOutcomeEnum.SENT
        )
    error_type = (tool_result.get("execution_metadata") or {}).get("error_type")
    return SendOutcomeEnum.REFUSED if error_type in _OLD_REFUSALS else SendOutcomeEnum.UNKNOWN


class ApprovalStateService:
    """Reads the state of a user's approvals."""

    def __init__(self, *, repository: ApprovalRepository) -> None:
        self._repository = repository

    async def for_user(
        self, *, approval_ids: Collection[str], user_id: str
    ) -> dict[str, ApprovalStateDTO]:
        """By approval id; ids that aren't this user's are left out. One query."""

        if not approval_ids:
            return {}

        rows = await self._repository.list_with_actions(
            approval_ids=approval_ids, requested_by=user_id
        )
        limits = ApprovalTimeLimits.at(datetime.now(UTC))

        return {
            approval.id: approval_state(
                status=approval.status,
                decision_type=approval.decision_type,
                decided_at=approval.decided_at,
                action=action,
                limits=limits,
                connection_id=approval.connection_id,
            )
            for approval, action in rows
        }
