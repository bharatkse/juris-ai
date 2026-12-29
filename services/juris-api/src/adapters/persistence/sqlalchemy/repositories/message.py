"""
Message repository.
"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.orm import aliased

from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.enums import MessageRoleEnum, MessageStatusEnum

if TYPE_CHECKING:
    from datetime import datetime

    from core.types import ConversationId, MessageId


# A finished message: its text is what was asked or answered.
_ANSWERED = (MessageStatusEnum.COMPLETE.value, MessageStatusEnum.INCOMPLETE.value)


class MessageRepository(
    BaseRepository[Message],
):
    """
    Repository responsible for Message persistence.
    """

    _model = Message

    async def create(
        self,
        message: Message,
    ) -> Message:
        """
        Persist a message.
        """

        return await self.persist(
            message,
        )

    async def get_by_id(
        self,
        *,
        message_id: MessageId,
    ) -> Message | None:
        """
        Retrieve a message by ID alone.

        Used where only the message ID is known up front (e.g. resuming
        a paused agent action, which carries its message ID but
        not conversation_id) -- get() above is preferred whenever the
        conversation_id is already known, since it also scopes the
        lookup to that conversation.
        """

        statement = self.select().where(
            self._model.id == message_id,
        )

        result = await self._session.execute(
            statement,
        )

        return result.scalar_one_or_none()

    async def get(
        self,
        *,
        conversation_id: ConversationId,
        message_id: MessageId,
    ) -> Message | None:
        """
        Retrieve a message.
        """

        statement = self.select().where(
            self._model.id == message_id,
            self._model.conversation_id == conversation_id,
        )

        result = await self._session.execute(
            statement,
        )

        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        conversation_id: ConversationId,
        limit: int | None = None,
    ) -> list[Message]:
        """
        Retrieve messages.

        Messages are always returned in chronological order.
        """

        statement = self.select().where(
            self._model.conversation_id == conversation_id,
        )

        if limit is None:
            statement = statement.order_by(
                self._model.created_at.asc(),
            )

        else:
            statement = statement.order_by(
                self._model.created_at.desc(),
            ).limit(
                limit,
            )

        result = await self._session.execute(
            statement,
        )

        messages = list(
            result.scalars().all(),
        )

        if limit is not None:
            messages.reverse()

        return messages

    async def list_page(
        self,
        *,
        conversation_id: ConversationId,
        offset: int,
        limit: int,
    ) -> tuple[builtins.list[Message], int]:
        """
        One page of a conversation's messages, oldest first, and the total.

        ``id`` breaks ties between messages with the same ``created_at``,
        so pages never overlap or skip a message.
        """

        statement = (
            self.select()
            .where(
                self._model.conversation_id == conversation_id,
            )
            .order_by(
                self._model.created_at.asc(),
                self._model.id.asc(),
            )
            .offset(offset)
            .limit(limit)
        )

        result = await self._session.execute(
            statement,
        )

        messages = list(
            result.scalars().all(),
        )

        total = await self._session.scalar(
            select(func.count())
            .select_from(self._model)
            .where(
                self._model.conversation_id == conversation_id,
            ),
        )

        return messages, total or 0

    async def list_by_role_since(
        self,
        *,
        conversation_id: ConversationId,
        role: MessageRoleEnum,
        after: datetime | None,
        limit: int,
    ) -> builtins.list[Message]:
        """
        Messages of one role created strictly after ``after`` (all of them
        when None), oldest first, at most ``limit``.

        Used by user-memory extraction, which must only ever read USER
        messages -- never assistant, tool or system content.
        """

        statement = self.select().where(
            self._model.conversation_id == conversation_id,
            self._model.role == role,
        )

        if after is not None:
            statement = statement.where(
                self._model.created_at > after,
            )

        result = await self._session.execute(
            statement.order_by(
                self._model.created_at.asc(),
            ).limit(
                limit,
            ),
        )

        return list(
            result.scalars().all(),
        )

    async def update(
        self,
        message: Message,
    ) -> Message:
        """
        Persist updates to a message.
        """

        await self.flush()

        await self.refresh(
            message,
        )

        return message

    # ------------------------------------------------------------------
    # Turn lifecycle (messages-design §4.2-4.3, chat.turn_lifecycle)
    # ------------------------------------------------------------------

    async def open_turn(
        self,
        *,
        user_message: Message,
        assistant_message: Message,
    ) -> tuple[Message, Message]:
        """
        Persist a turn's USER message and its ``streaming`` ASSISTANT
        placeholder together. The caller commits.
        """

        self._session.add_all([user_message, assistant_message])

        await self.flush()

        return user_message, assistant_message

    async def finalize(
        self,
        message: Message,
    ) -> Message:
        """
        Flush the caller's updates to a finalized ASSISTANT message.
        """

        return await self.update(message)

    async def mark_failed(
        self,
        *,
        message_id: MessageId,
        status: MessageStatusEnum,
        error_code: str,
    ) -> bool:
        """
        Set a still-``streaming`` message to ``failed`` or ``cancelled``.
        Run on a session of its own (the request's was rolled back); the
        caller commits. False when the message was not streaming (already
        finalized, or never committed).
        """

        result = await self._session.execute(
            update(self._model)
            .where(
                self._model.id == message_id,
                self._model.status == MessageStatusEnum.STREAMING.value,
            )
            .values(status=status.value, error_code=error_code),
        )

        return bool(getattr(result, "rowcount", 0))

    async def list_for_context(
        self,
        *,
        conversation_id: ConversationId,
        limit: int,
    ) -> builtins.list[Message]:
        """
        The most recent ``limit`` messages that belong in the LLM context,
        oldest first: finished messages only (complete, and an answer
        saved as incomplete), without a HITL placeholder
        whose resumed answer exists, and without the USER message of a
        turn that failed or was cancelled (decision 3).
        """

        result = await self._session.execute(
            self.select()
            .where(
                self._model.conversation_id == conversation_id,
                *self._context_filter(),
            )
            .order_by(
                self._model.created_at.desc(),
                self._model.id.desc(),
            )
            .limit(limit),
        )

        messages = list(result.scalars().all())
        messages.reverse()

        return messages

    async def list_unsummarized(
        self,
        *,
        conversation_id: ConversationId,
        after: datetime | None,
        limit: int,
    ) -> builtins.list[Message]:
        """
        Context messages (see list_for_context) created strictly after
        the summary anchor ``after`` (all of them when None), oldest
        first, at most ``limit``. The anchor is applied in SQL.
        """

        statement = self.select().where(
            self._model.conversation_id == conversation_id,
            *self._context_filter(),
        )

        if after is not None:
            statement = statement.where(
                self._model.created_at > after,
            )

        result = await self._session.execute(
            statement.order_by(
                self._model.created_at.asc(),
                self._model.id.asc(),
            ).limit(limit),
        )

        return list(result.scalars().all())

    def _context_filter(self) -> tuple[ColumnElement[bool], ...]:
        model = self._model
        later = aliased(Message)
        answer = aliased(Message)

        resumed_answer_exists = exists().where(
            later.parent_message_id == model.parent_message_id,
            later.role == MessageRoleEnum.ASSISTANT,
            later.status.in_(_ANSWERED),
            later.created_at > model.created_at,
        )

        turn_ended_badly = exists().where(
            answer.parent_message_id == model.id,
            answer.request_id == model.request_id,
            answer.role == MessageRoleEnum.ASSISTANT,
            answer.status.in_(
                [MessageStatusEnum.FAILED.value, MessageStatusEnum.CANCELLED.value],
            ),
        )

        return (
            model.status.in_(_ANSWERED),
            or_(
                model.role != MessageRoleEnum.ASSISTANT,
                and_(model.parent_message_id.is_not(None), ~resumed_answer_exists),
                model.parent_message_id.is_(None),
            ),
            or_(
                model.role != MessageRoleEnum.USER,
                ~turn_ended_badly,
            ),
        )
