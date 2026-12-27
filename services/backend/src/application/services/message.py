"""
Message service.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from application.services.base import BaseService
from core.enums import AnswerCompletenessEnum, MessageRoleEnum, MessageStatusEnum
from core.exceptions.database import DatabaseError

if TYPE_CHECKING:
    from datetime import datetime

    from agentic.orchestration.schemas.response import OrchestratorResponse
    from core.types import ConversationId, MessageId

logger = get_logger(__name__)


def citations_payload(
    *,
    citations: Sequence[BaseModel],
    sources: Sequence[BaseModel],
) -> dict[str, Any] | None:
    """
    The {"citations": [...], "sources": [...]} payload stored on an
    ASSISTANT message's ``citations`` column, or None when the answer
    carried neither -- a turn with nothing to cite doesn't store {}.
    """

    if not citations and not sources:
        return None

    return {
        "citations": [item.model_dump(mode="json") for item in citations],
        "sources": [item.model_dump(mode="json") for item in sources],
    }


def answer_status(response: OrchestratorResponse) -> MessageStatusEnum:
    """The status an answer is saved with: incomplete when its text is."""

    if response.metadata.completeness is AnswerCompletenessEnum.INCOMPLETE:
        return MessageStatusEnum.INCOMPLETE
    return MessageStatusEnum.COMPLETE


class MessageService(BaseService):
    """
    Business logic for conversation messages.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        repository: MessageRepository,
        status_session_factory: Callable[[], AsyncSession] | None = None,
    ) -> None:
        super().__init__(session)
        self._repository = repository
        # Where mark_failed() writes: a session of its own, because the
        # request's session has been rolled back by then. None: the
        # request session (unit tests).
        self._status_session_factory = status_session_factory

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
        status: MessageStatusEnum = MessageStatusEnum.COMPLETE,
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
            status=status.value,
        )

        try:
            message = await self._repository.create(
                message,
            )

            logger.info(
                "Message created.",
                extra={
                    "operation": "create_message",
                    "conversation_id": str(conversation_id),
                    "message_id": str(message.id),
                    "request_id": str(request_id),
                    "role": role.value,
                },
            )

            return message

        except SQLAlchemyError as exc:
            logger.exception(
                "Database error while creating message.",
                extra={
                    "operation": "create_message",
                    "conversation_id": str(conversation_id),
                    "request_id": str(request_id),
                    "role": role.value,
                },
            )

            raise DatabaseError(
                "Failed to create message.",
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

    # ------------------------------------------------------------------
    # Turn lifecycle (messages-design §4.2, chat.turn_lifecycle)
    # ------------------------------------------------------------------

    async def open_turn(
        self,
        *,
        conversation_id: ConversationId,
        request_id: UUID,
        content: str,
    ) -> tuple[Message, Message]:
        """
        Create a turn's USER message (complete) and its ASSISTANT message
        (``streaming``, empty, parented to the USER message). The caller
        commits.
        """

        user_message = Message(
            conversation_id=conversation_id,
            request_id=request_id,
            role=MessageRoleEnum.USER,
            content=content,
            message_metadata={},
            status=MessageStatusEnum.COMPLETE.value,
        )

        try:
            await self._repository.persist(user_message)

            assistant_message = Message(
                conversation_id=conversation_id,
                request_id=request_id,
                parent_message_id=user_message.id,
                role=MessageRoleEnum.ASSISTANT,
                content="",
                message_metadata={},
                status=MessageStatusEnum.STREAMING.value,
            )

            await self._repository.persist(assistant_message)

        except SQLAlchemyError as exc:
            logger.exception(
                "Database error while opening a chat turn.",
                extra={
                    "operation": "open_turn",
                    "conversation_id": str(conversation_id),
                    "request_id": str(request_id),
                },
            )

            raise DatabaseError(
                "Failed to open the chat turn.",
            ) from exc

        return user_message, assistant_message

    async def finalize(
        self,
        *,
        message: Message,
        content: str,
        metadata: dict[str, Any],
        citations: dict[str, Any] | None,
        status: MessageStatusEnum = MessageStatusEnum.COMPLETE,
    ) -> Message:
        """
        Fill a ``streaming`` ASSISTANT message with its answer and mark it
        finished (``status``). The caller commits.
        """

        message.content = content
        message.message_metadata = metadata
        message.citations = citations
        message.status = status.value
        message.error_code = None

        return await self._repository.finalize(message)

    async def mark_failed(
        self,
        *,
        message_id: MessageId,
        status: MessageStatusEnum,
        error_code: str,
    ) -> None:
        """
        Mark a still-``streaming`` ASSISTANT message ``failed`` or
        ``cancelled`` with its error code, and commit, on a session of
        its own. Never raises: the request's own error is what the caller
        reports.
        """

        try:
            if self._status_session_factory is None:
                await self._repository.mark_failed(
                    message_id=message_id,
                    status=status,
                    error_code=error_code,
                )
                await self.commit()
                return

            async with self._status_session_factory() as session:
                await MessageRepository(session=session).mark_failed(
                    message_id=message_id,
                    status=status,
                    error_code=error_code,
                )
                await session.commit()

        except Exception:
            logger.exception(
                "Could not mark the chat turn as ended.",
                extra={
                    "operation": "mark_failed",
                    "message_id": str(message_id),
                    "status": status.value,
                    "error_code": error_code,
                },
            )

    async def list_for_context(
        self,
        *,
        conversation_id: ConversationId,
        limit: int,
    ) -> builtins.list[Message]:
        """
        The recent messages that belong in the LLM context, oldest first
        (see MessageRepository.list_for_context).
        """

        return await self._repository.list_for_context(
            conversation_id=conversation_id,
            limit=limit,
        )

    async def list_unsummarized(
        self,
        *,
        conversation_id: ConversationId,
        after: datetime | None,
        limit: int,
    ) -> builtins.list[Message]:
        """
        Context messages after the summary anchor, oldest first (see
        MessageRepository.list_unsummarized).
        """

        return await self._repository.list_unsummarized(
            conversation_id=conversation_id,
            after=after,
            limit=limit,
        )
