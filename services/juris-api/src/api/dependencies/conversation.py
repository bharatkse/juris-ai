"""
Conversation dependencies.
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.conversation import (
    ConversationRepository,
)
from adapters.persistence.sqlalchemy.session import get_db_session
from application.services.conversation import ConversationService
from application.services.conversation_deletion import ConversationDeletions


def get_conversation_repository(
    session: AsyncSession = Depends(
        get_db_session,
    ),
) -> ConversationRepository:
    """
    Create a ConversationRepository.
    """

    return ConversationRepository(
        session=session,
    )


def get_conversation_deletions(request: Request) -> ConversationDeletions | None:
    """The process's listener for deletes (main.py's lifespan)."""

    deletions: ConversationDeletions | None = getattr(
        request.app.state, "conversation_deletions", None
    )
    return deletions


def get_conversation_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    repository: ConversationRepository = Depends(
        get_conversation_repository,
    ),
    deletions: ConversationDeletions | None = Depends(get_conversation_deletions),
) -> ConversationService:
    """
    Create a ConversationService.
    """

    return ConversationService(
        session=session,
        repository=repository,
        deletions=deletions,
    )
