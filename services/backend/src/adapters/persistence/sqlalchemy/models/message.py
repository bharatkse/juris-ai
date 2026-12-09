"""
Message ORM model (table ``conversation_events`` until RN-C1).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import JSON, Enum, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin, TimestampMixin
from core.enums import MessageRoleEnum, MessageStatusEnum

if TYPE_CHECKING:
    from .agent_action import AgentAction
    from .conversation import Conversation


class Message(
    Base,
    PrimaryKeyMixin,
    TimestampMixin,
):
    """
    One message in a conversation: a user message or an assistant answer.

    An assistant message points at the user message it answers through
    ``parent_message_id``; a resumed HITL answer points at the same user
    message.

    A request can produce at most one message per role. This is enforced
    by the database using ``conversation_id``, ``request_id``, and
    ``role``.
    """

    __tablename__ = "conversation_events"

    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "request_id",
            "role",
            name="uq_conversation_event_request_role",
        ),
    )

    _id_prefix = "evnt"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id"),
        nullable=False,
        index=True,
    )

    request_id: Mapped[UUID] = mapped_column(
        nullable=False,
        index=True,
    )

    parent_message_id: Mapped[str | None] = mapped_column(
        "parent_event_id",
        ForeignKey("conversation_events.id"),
        nullable=True,
        index=True,
    )

    role: Mapped[MessageRoleEnum] = mapped_column(
        Enum(
            MessageRoleEnum,
            native_enum=False,
            length=20,
        ),
        nullable=False,
    )

    # Uncapped (MSG-1): the API caps user input at 10,000 characters
    # (api/schemas/chat.py); an answer may be longer.
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # MessageStatusEnum value. Existing rows and USER rows are complete;
    # with chat.turn_lifecycle an ASSISTANT row is streaming until its
    # turn is finalized as complete, failed or cancelled.
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=MessageStatusEnum.COMPLETE.value,
        server_default=MessageStatusEnum.COMPLETE.value,
    )

    # The failed turn's AppError.error_code, or CLIENT_DISCONNECTED for a
    # cancelled one. Never exception text.
    error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    message_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "event_metadata",
        JSON,
        nullable=True,
    )

    # Populated for ASSISTANT messages only: {"citations": [...],
    # "sources": [...]} -- the same Citation/Source payloads
    # OrchestratorResponse already carries, mirrored here so a
    # reopened past conversation can show what backed a prior answer.
    # Previously dropped at this persistence boundary: ChatService only
    # persisted content + ResponseMetadata (agents/workflow), even
    # though citations/sources were already present on the response
    # DTO all along -- they just never made it into the write.
    citations: Mapped[dict[str, Any] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    conversation: Mapped[Conversation] = relationship(
        back_populates="messages",
        foreign_keys="Message.conversation_id",
    )

    parent_message: Mapped[Message | None] = relationship(
        back_populates="child_messages",
        remote_side="Message.id",
    )

    child_messages: Mapped[list[Message]] = relationship(
        back_populates="parent_message",
    )

    agent_actions: Mapped[list[AgentAction]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return (
            "Message("
            f"id={self.id!r}, "
            f"request_id={self.request_id!r}, "
            f"role={self.role.value!r}"
            ")"
        )
