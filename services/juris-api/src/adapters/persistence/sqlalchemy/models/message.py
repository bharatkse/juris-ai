"""
Message ORM model (table ``messages``; ``conversation_events`` before RN-C1).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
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

    __tablename__ = "messages"

    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "request_id",
            "role",
            name="uq_messages_request_role",
        ),
        # ck_messages_status (naming convention).
        CheckConstraint(
            "status IN ('streaming', 'complete', 'incomplete', 'failed', 'cancelled')",
            name="status",
        ),
        # History, context, summarization and extraction ordering (MSG-1).
        # Replaces the single-column conversation_id index: the unique
        # constraint above also leads with conversation_id.
        Index(
            "ix_messages_conversation_created",
            "conversation_id",
            "created_at",
            "id",
        ),
        # Turns still in flight, for the stuck-turn sweeper (MSG-1).
        Index(
            "ix_messages_streaming_updated_at",
            "updated_at",
            postgresql_where=text("status = 'streaming'"),
        ),
    )

    _id_prefix = "msg"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id"),
        nullable=False,
    )

    request_id: Mapped[UUID] = mapped_column(
        nullable=False,
        index=True,
    )

    parent_message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id"),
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
