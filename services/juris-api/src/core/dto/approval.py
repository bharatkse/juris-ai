"""
Approval-related data transfer objects.

Approval represents a human decision required before
a concrete AgentAction can continue to execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from core.enums import (
    ApprovalDecisionEnum,
    ApprovalPolicyDecisionEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    NotSentReasonEnum,
    SendOutcomeEnum,
)


@dataclass(frozen=True, slots=True)
class ApprovalPolicyResultDTO:
    """
    Result of evaluating whether an action requires
    human approval.

    This is a policy decision only. It is not a persisted
    approval request.
    """

    decision: ApprovalPolicyDecisionEnum
    reason: str

    @property
    def requires_approval(self) -> bool:
        """
        Return whether human approval is required.
        """

        return self.decision == ApprovalPolicyDecisionEnum.REQUIRE_APPROVAL

    @property
    def allowed_without_approval(self) -> bool:
        """
        Return whether the action can continue without HITL.
        """

        return self.decision == ApprovalPolicyDecisionEnum.ALLOW


@dataclass(frozen=True, slots=True)
class ApprovalRequestDTO:
    """
    Data required to create a human approval request.

    The approval ID and creation timestamp are generated
    by persistence.
    """

    agent_action_id: str
    requested_by: str
    expires_at: datetime

    status: ApprovalStatusEnum = ApprovalStatusEnum.WAITING


@dataclass(frozen=True, slots=True)
class ApprovalDecisionRequestDTO:
    """
    Represents a human decision submitted for an approval.

    EDIT may optionally provide a modified action payload.
    """

    decision: ApprovalDecisionEnum

    edited_payload: dict[str, Any] | None = None

    decision_reason: str | None = None

    # Of the draft the user was shown (ApprovalDraftDTO). Needed to approve or edit.
    draft_fingerprint: str | None = None

    @property
    def is_approve(self) -> bool:
        """
        Return whether the decision is APPROVE.
        """

        return self.decision == ApprovalDecisionEnum.APPROVE

    @property
    def is_reject(self) -> bool:
        """
        Return whether the decision is REJECT.
        """

        return self.decision == ApprovalDecisionEnum.REJECT

    @property
    def is_edit(self) -> bool:
        """
        Return whether the decision is EDIT.
        """

        return self.decision == ApprovalDecisionEnum.EDIT


@dataclass(frozen=True, slots=True)
class ApprovalResponseDTO:
    """
    Represents a persisted human approval request.

    An approval is bound to exactly one AgentAction.
    """

    approval_id: str

    agent_action_id: str

    requested_by: str

    approved_by: str | None

    status: ApprovalStatusEnum

    decision_type: ApprovalDecisionEnum | None

    decision_reason: str | None

    edited_payload: dict[str, Any] | None

    edited_fingerprint: str | None

    expires_at: datetime

    created_at: datetime

    decided_at: datetime | None

    # Approved for the user's own account.
    from_own_account: bool = False

    @property
    def is_expired(self) -> bool:
        """
        Return whether the approval has expired.
        """

        return (
            datetime.now(
                self.expires_at.tzinfo,
            )
            >= self.expires_at
        )

    @property
    def is_waiting(self) -> bool:
        """
        Return whether the approval is waiting for a decision.
        """

        return self.status == ApprovalStatusEnum.WAITING

    @property
    def is_approved(self) -> bool:
        """
        Return whether the approval is approved.
        """

        return self.status == ApprovalStatusEnum.APPROVED

    @property
    def is_rejected(self) -> bool:
        """
        Return whether the approval is rejected.
        """

        return self.status == ApprovalStatusEnum.REJECTED

    @property
    def is_edited(self) -> bool:
        """
        Return whether the approval was edited.
        """

        return self.status == ApprovalStatusEnum.EDITED

    @property
    def is_decided(self) -> bool:
        """
        Return whether a human decision has been made.
        """

        return self.status in {
            ApprovalStatusEnum.APPROVED,
            ApprovalStatusEnum.REJECTED,
            ApprovalStatusEnum.EDITED,
        }

    @property
    def is_active(self) -> bool:
        """
        Return whether the approval is still actionable.
        """

        return self.status == ApprovalStatusEnum.WAITING and not self.is_expired


@dataclass(frozen=True, slots=True)
class SendRouteDTO:
    """Where an approved message goes."""

    # The MCP gateway's name of the server, or ours if it is called directly.
    server: str

    # A test server that delivers nothing. None: not known right now.
    sandbox: bool | None

    # Whether it sends from the user's own connected account. None: not known.
    needs_connection: bool | None = False

    # Of which integration, by the gateway's name. None: of none, or not known.
    integration: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalDraftDTO:
    """The message an approval is for, exactly as it would be sent."""

    approval_id: str

    tool_name: str

    # None: sending isn't set up.
    route: SendRouteDTO | None

    fields: dict[str, Any]

    # Names of fields the tool would refuse. Such a draft can only be rejected
    # or edited.
    invalid_fields: tuple[str, ...]

    fingerprint: str

    # The address it is sent from. None: not the user's own, or none connected.
    sender: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalStateDTO:
    """What a user is shown about an approval and the action it covers."""

    status: ApprovalStatusEnum

    # None while undecided.
    resume_status: HitlResumeStatusEnum | None = None

    # None while undecided, and for a rejection.
    send_outcome: SendOutcomeEnum | None = None

    # Whether POST /approvals/{id}/resume would be accepted.
    can_retry: bool = False

    # Why a message was not sent, when it was held back on purpose.
    not_sent_reason: NotSentReasonEnum | None = None

    # When the limit that held it back has room again.
    retry_at: datetime | None = None

    # Whether POST /approvals/{id}/renew would be accepted.
    can_renew: bool = False

    # It goes out, or went out, from the user's own account.
    from_own_account: bool = False
