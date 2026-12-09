"""
Message repository.
"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository

if TYPE_CHECKING:
    from datetime import datetime

    from core.enums import MessageRoleEnum
    from core.types import ConversationId, MessageId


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
