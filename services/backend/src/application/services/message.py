"""
Message service.
"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from application.services.base import BaseService
from core.enums import MessageRoleEnum
from core.exceptions.database import DatabaseError

if TYPE_CHECKING:
    from core.types import ConversationId, MessageId

logger = get_logger(__name__)


class MessageService(BaseService):
    """
    Business logic for conversation messages.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        repository: MessageRepository,
    ) -> None:
        super().__init__(session)
        self._repository = repository

    async def create(
        self,
        *,
        conversation_id: ConversationId,
        request_id: UUID,
        role: MessageRoleEnum,
        content: str,
        parent_message_id: MessageId | None = None,
        metadata: dict[str, Any] | None = None,
        citations: dict[str, Any] | None = None,
    ) -> Message:
        """
        Create and persist a message.

        ``citations`` is the {"citations": [...], "sources": [...]}
        payload backing an ASSISTANT message's answer, when any were
        produced -- left None for USER messages and for answers with no
        citations/sources.

        Transaction ownership remains with the calling service.
        """

        message = Message(
            conversation_id=conversation_id,
            request_id=request_id,
            parent_message_id=parent_message_id,
            role=role,
            content=content,
            message_metadata=metadata or {},
            citations=citations,
        )

        try:
            message = await self._repository.create(
                message,
            )

            logger.info(
                "Conversation event created.",
                extra={
                    "operation": "create_conversation_event",
                    "conversation_id": str(conversation_id),
                    "event_id": str(message.id),
                    "request_id": str(request_id),
                    "role": role.value,
                },
            )

            return message

        except SQLAlchemyError as exc:
            logger.exception(
                "Database error while creating conversation event.",
                extra={
                    "operation": "create_conversation_event",
                    "conversation_id": str(conversation_id),
                    "request_id": str(request_id),
                    "role": role.value,
                },
            )

            raise DatabaseError(
                "Failed to create conversation event.",
            ) from exc

    async def list(
        self,
        *,
        conversation_id: ConversationId,
        limit: int | None = 20,
    ) -> list[Message]:
        """
        Retrieve conversation history.

        Messages are returned in chronological order.
        """

        return await self._repository.list(
            conversation_id=conversation_id,
            limit=limit,
        )

    async def list_page(
        self,
        *,
        conversation_id: ConversationId,
        offset: int,
        limit: int,
    ) -> tuple[builtins.list[Message], int]:
        """
        One page of a conversation's stored messages, oldest first, and
        the total. The caller checks the user owns the conversation.
        """

        return await self._repository.list_page(
            conversation_id=conversation_id,
            offset=offset,
            limit=limit,
        )

    async def get_by_id(
        self,
        *,
        message_id: MessageId,
    ) -> Message | None:
        """
        Retrieve a message by ID alone, when its
        conversation_id isn't already known (e.g. resuming a paused
        agent action -- see application.services.hitl_resume).
        """

        return await self._repository.get_by_id(
            message_id=message_id,
        )
