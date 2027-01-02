"""
Message response schema: one stored message, as returned by POST /chat
(``user_message``/``assistant_message``) and by
GET /conversations/{id}/messages.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, computed_field

from agentic.orchestration.schemas.response import Citation, Source
from core.enums import AnswerBasisEnum, MessageRoleEnum, MessageStatusEnum
from core.types import ConversationId, MessageId

if TYPE_CHECKING:
    from adapters.persistence.sqlalchemy.models.message import Message
    from core.dto.approval import ApprovalStateDTO


def approval_id_of(message: Message) -> str | None:
    """The approval a stored message asked for, if any."""

    approval = (message.message_metadata or {}).get("approval")
    approval_id = approval.get("approval_id") if isinstance(approval, dict) else None
    return approval_id if isinstance(approval_id, str) else None


class MessageResponse(BaseModel):
    """
    A message stored in a conversation: a user's message or an
    assistant's answer, including an answer saved after an approval
    was decided.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    id: MessageId

    conversation_id: ConversationId

    parent_message_id: MessageId | None = Field(
        default=None,
        description=(
            "The user message an assistant answer replies to, including an "
            "answer saved after an approval. Absent for a user message."
        ),
    )

    role: MessageRoleEnum

    status: MessageStatusEnum = Field(
        default=MessageStatusEnum.COMPLETE,
        description=(
            "`complete` for every user message and every finished answer; "
            "`incomplete` for an answer whose text stopped before it was "
            "finished. An answer is `streaming` while its turn runs, `failed` when the turn "
            "ended with an error and `cancelled` when the client left before it "
            "was saved; both then have empty content and an `error_code`."
        ),
    )

    error_code: str | None = Field(
        default=None,
        description=(
            "Why a `failed` or `cancelled` answer has no content: the error code "
            "the request ended with, or `CLIENT_DISCONNECTED`. Absent otherwise."
        ),
    )

    content: str

    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "What was stored with the message. An assistant answer carries the "
            "agents and workflow that produced it, plus `approval` when it asked "
            "for one (its `status`, `resume_status`, `send_outcome`, `can_retry`, "
            "`not_sent_reason`, `retry_at`, `can_renew` and `from_own_account` are current, as in "
            "the approvals API) and `guardrail` when a guardrail acted. An answer saved "
            "after an approval carries `resumed_agent_action_id`."
        ),
    )

    answer_basis: AnswerBasisEnum | None = Field(
        default=None,
        description=(
            "For an assistant answer: what it rests on, from "
            "`metadata.answer_basis`. `general_knowledge` means nothing in the "
            "library covered the question (or document search is off), so the "
            "answer has no citations; the content carries no label for it. "
            "Absent for a user message and for an answer that was not gated."
        ),
    )

    citations: list[Citation] = Field(
        default_factory=list,
    )

    sources: list[Source] = Field(
        default_factory=list,
    )

    created_at: datetime

    @computed_field(  # type: ignore[prop-decorator]
        description="Deprecated: use `parent_message_id`.",
        json_schema_extra={"deprecated": True},
    )
    @property
    def parent_event_id(self) -> MessageId | None:
        return self.parent_message_id

    @classmethod
    def from_message(
        cls,
        message: Message,
        *,
        approvals: Mapping[str, ApprovalStateDTO] | None = None,
    ) -> MessageResponse:
        """
        Build the response from a stored message, whose ``citations``
        column holds {"citations": [...], "sources": [...]} or None.

        approvals: current approval states by id. The stored ``approval`` is
        the request as it was made, so its state is replaced by this one.
        """

        stored = message.citations or {}
        metadata = message.message_metadata or {}
        basis = metadata.get("answer_basis")

        state = (approvals or {}).get(approval_id_of(message) or "")
        if state is not None:
            metadata = {**metadata, "approval": {**metadata["approval"], **asdict(state)}}

        return cls(
            id=message.id,
            conversation_id=message.conversation_id,
            parent_message_id=message.parent_message_id,
            role=message.role,
            status=MessageStatusEnum(message.status or MessageStatusEnum.COMPLETE),
            error_code=message.error_code,
            content=message.content,
            metadata=metadata,
            # Unknown or missing values (older rows) read as None.
            answer_basis=(
                AnswerBasisEnum(basis)
                if isinstance(basis, str) and basis in AnswerBasisEnum._value2member_map_
                else None
            ),
            citations=stored.get("citations") or [],
            sources=stored.get("sources") or [],
            created_at=message.created_at,
        )
