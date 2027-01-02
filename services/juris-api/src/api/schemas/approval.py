"""
Approval API schemas.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from api.schemas.chat import UsageWarning
from core.enums import (
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    NotSentReasonEnum,
    SendOutcomeEnum,
)


class ApprovalDecisionRequest(BaseModel):
    """
    Request to apply a decision to an approval request.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    decision: ApprovalDecisionEnum = Field(
        description="Decision to apply to the approval request.",
    )

    edited_payload: dict[str, Any] | None = None

    decision_reason: str | None = None

    draft_fingerprint: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Required to approve or edit: the `fingerprint` of `GET /approvals/{id}/draft`, "
            "so the decision is about the message the user was shown."
        ),
    )

    @model_validator(mode="after")
    def _a_send_needs_its_fingerprint(self) -> Self:
        if self.decision is not ApprovalDecisionEnum.REJECT and not self.draft_fingerprint:
            raise ValueError("draft_fingerprint is required to approve or edit.")
        return self


class SendRoute(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    server: str

    sandbox: bool | None = Field(
        default=None,
        description="Whether it is a test server that delivers nothing. Absent: not known right now.",
    )


class ApprovalDraftResponse(BaseModel):
    """The message an approval is for, exactly as it would be sent."""

    model_config = ConfigDict(from_attributes=True)

    approval_id: str

    tool_name: str

    route: SendRoute | None = Field(
        default=None,
        description="Where the message goes. Absent: sending isn't set up.",
    )

    fields: dict[str, Any] = Field(
        description=(
            "Every field of the message, as stored. Untrusted text: show it as plain text, "
            "and a field you don't know as well."
        ),
    )

    invalid_fields: list[str] = Field(
        description="Names of fields that can't be sent like this. Reject or edit it.",
    )

    fingerprint: str = Field(
        description="Send it back as `draft_fingerprint` to approve or edit this message.",
    )


class ApprovalResumeRequest(BaseModel):
    """
    Retrying a resume takes no parameters, in the query or the body: an
    unknown one, such as `force`, is refused instead of ignored.
    """

    model_config = ConfigDict(
        extra="forbid",
    )


class ApprovalResponse(BaseModel):
    """
    Approval request returned by the API.

    Field names mirror ApprovalResponseDTO (core/dto/approval.py)
    exactly -- ApprovalLifecycleService.process() returns that DTO
    (via the persisted Approval entity's to_dto()), and this schema is
    built from it with from_attributes=True, so a name here that
    doesn't exist on the DTO fails validation on every call. Previously
    named `action_id`/`action_fingerprint`, neither a real attribute on
    the DTO (it has `agent_action_id`, no fingerprint field at all --
    that lives on AgentAction, not Approval) -- this endpoint 500'd on
    every decision, after the decision itself was already durably
    recorded. Found while building the HITL approve-flow E2E test
    (tests/e2e/test_hitl_approval_flow.py), which exercises this
    response shape for real.
    """

    model_config = ConfigDict(
        from_attributes=True,
    )

    approval_id: str

    agent_action_id: str

    requested_by: str

    status: ApprovalStatusEnum

    created_at: datetime

    expires_at: datetime

    # Not on ApprovalResponseDTO: the endpoint sets these from
    # HitlResumeService's result after the decision is committed.
    resume_status: HitlResumeStatusEnum | None = Field(
        default=None,
        description="Whether the conversation continued after the decision.",
    )

    send_outcome: SendOutcomeEnum | None = Field(
        default=None,
        description=(
            "What happened to the approved message. `not_sent`: proven not to have "
            "started. `unknown`: it may have been sent, and is never sent again. "
            "Absent for a rejection."
        ),
    )

    can_retry: bool = Field(
        default=False,
        description=(
            "Whether `POST /approvals/{id}/resume` would be accepted. False with "
            "`send_outcome` `not_sent`: the approval is too old to send it."
        ),
    )

    not_sent_reason: NotSentReasonEnum | None = Field(
        default=None,
        description=(
            "With `send_outcome` `not_sent`: why the message was held back. The user's or "
            "everyone's send limit, the sends could not be counted, the MCP gateway did "
            "not accept the approval or could not check it, sending is switched off, or the server may not be sent "
            "to directly. Absent when it simply could not be sent."
        ),
    )

    retry_at: datetime | None = Field(
        default=None,
        description="When the limit in `not_sent_reason` has room again; nothing retries by itself.",
    )

    # As on /chat: the resumed turn left a token quota window at 80% or
    # more (absent otherwise).
    usage_warning: UsageWarning | None = None
