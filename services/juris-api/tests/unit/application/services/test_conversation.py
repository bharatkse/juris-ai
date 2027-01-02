"""
Unit tests for ConversationService.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from application.services.conversation import ConversationService
from core.constants import DEFAULT_CONVERSATION_TITLE
from core.exceptions.database import DatabaseError
from tests.builders.api.schemas import build_create_conversation_request
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.user import UserFactory


@pytest.mark.asyncio
async def test_create_creates_conversation(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
) -> None:
    """
    It should create a conversation.
    """

    user = UserFactory.build()

    conversation = ConversationFactory.build(
        user_id=user.id,
        title="Legal",
    )

    mock_conversation_repository.create.return_value = conversation

    conversation_service.commit = AsyncMock()
    conversation_service.rollback = AsyncMock()

    request = build_create_conversation_request(
        title="Legal",
    )

    created = await conversation_service.create(
        user_id=user.id,
        request=request,
    )

    assert created is conversation

    mock_conversation_repository.create.assert_awaited_once()

    created_conversation = mock_conversation_repository.create.await_args.args[0]

    assert created_conversation.title == request.title
    assert created_conversation.user_id == user.id

    conversation_service.commit.assert_awaited_once_with()
    conversation_service.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_uses_default_title(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
    mock_user_repository: MagicMock,
) -> None:
    """
    It should use the default title when one is not provided.
    """

    user = UserFactory.build()

    mock_user_repository.get.return_value = user

    mock_conversation_repository.create.side_effect = lambda conversation: conversation

    conversation_service.commit = AsyncMock()
    conversation_service.rollback = AsyncMock()

    request = build_create_conversation_request(
        title=None,
    )

    conversation = await conversation_service.create(
        request=request,
        user_id=user.id,
    )

    assert conversation.title == DEFAULT_CONVERSATION_TITLE

    created_conversation = mock_conversation_repository.create.await_args.args[0]

    assert created_conversation.title == DEFAULT_CONVERSATION_TITLE
    assert created_conversation.user_id == user.id

    conversation_service.commit.assert_awaited_once_with()
    conversation_service.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_uses_custom_title(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
    mock_user_repository: MagicMock,
) -> None:
    """
    It should preserve a custom title.
    """

    user = UserFactory.build()

    mock_user_repository.get.return_value = user

    mock_conversation_repository.create.side_effect = lambda conversation: conversation

    conversation_service.commit = AsyncMock()
    conversation_service.rollback = AsyncMock()

    request = build_create_conversation_request(
        title="Legal Advice",
    )

    conversation = await conversation_service.create(
        request=request,
        user_id=user.id,
    )

    assert conversation.title == "Legal Advice"

    created_conversation = mock_conversation_repository.create.await_args.args[0]

    assert created_conversation.title == "Legal Advice"
    assert created_conversation.user_id == user.id

    conversation_service.commit.assert_awaited_once_with()
    conversation_service.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_rolls_back_when_repository_fails(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
) -> None:
    """
    It should roll back when conversation creation fails.
    """

    user = UserFactory.build()

    mock_conversation_repository.create.side_effect = SQLAlchemyError(
        "Database error",
    )

    conversation_service.commit = AsyncMock()
    conversation_service.rollback = AsyncMock()

    request = build_create_conversation_request(
        title="Legal",
    )

    with pytest.raises(DatabaseError):
        await conversation_service.create(
            user_id=user.id,
            request=request,
        )

    mock_conversation_repository.create.assert_awaited_once()

    conversation_service.rollback.assert_awaited_once_with()
    conversation_service.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_rolls_back_when_commit_fails(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
) -> None:
    """
    It should roll back when committing the conversation fails.
    """

    user = UserFactory.build()

    conversation = ConversationFactory.build(
        user_id=user.id,
    )

    mock_conversation_repository.create.return_value = conversation

    conversation_service.commit = AsyncMock(
        side_effect=SQLAlchemyError(
            "Commit failed",
        ),
    )

    conversation_service.rollback = AsyncMock()

    request = build_create_conversation_request(
        title="Legal",
    )

    with pytest.raises(DatabaseError):
        await conversation_service.create(
            user_id=user.id,
            request=request,
        )

    mock_conversation_repository.create.assert_awaited_once()

    conversation_service.commit.assert_awaited_once_with()
    conversation_service.rollback.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_get_returns_conversation(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
) -> None:
    """
    It should return the requested conversation.
    """

    conversation = ConversationFactory.build()

    mock_conversation_repository.get.return_value = conversation

    found = await conversation_service.get(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    assert found is conversation

    mock_conversation_repository.get.assert_awaited_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )


@pytest.fixture
def cancel_unsent(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    cancel = AsyncMock(return_value=[])
    monkeypatch.setattr("application.services.conversation.cancel_unsent", cancel)
    return cancel


@pytest.fixture
def deletions(conversation_service: ConversationService) -> MagicMock:
    listener = MagicMock(announce=AsyncMock())
    conversation_service._deletions = listener
    return listener


@pytest.mark.asyncio
async def test_archive_archives_conversation(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
    cancel_unsent: AsyncMock,
    deletions: MagicMock,
) -> None:
    """
    It should archive a conversation.
    """

    conversation = ConversationFactory.build()

    mock_conversation_repository.get.return_value = conversation
    mock_conversation_repository.lock_to_delete.return_value = conversation

    conversation_service.commit = AsyncMock()
    conversation_service.rollback = AsyncMock()

    result = await conversation_service.archive(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    assert result == []
    cancel_unsent.assert_awaited_once_with(
        session=conversation_service._session, conversation_id=conversation.id
    )
    deletions.announce.assert_awaited_once_with(conversation.id)
    assert conversation.is_active is False

    mock_conversation_repository.get.assert_awaited_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    mock_conversation_repository.lock_to_delete.assert_awaited_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    conversation_service.commit.assert_awaited_once_with()
    conversation_service.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_archive_rolls_back_when_repository_fails(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
    cancel_unsent: AsyncMock,
    deletions: MagicMock,
) -> None:
    """
    It should roll back when archiving fails.
    """

    conversation = ConversationFactory.build()

    mock_conversation_repository.get.return_value = conversation

    mock_conversation_repository.lock_to_delete.side_effect = SQLAlchemyError(
        "Archive failed",
    )

    conversation_service.commit = AsyncMock()
    conversation_service.rollback = AsyncMock()

    with pytest.raises(DatabaseError):
        await conversation_service.archive(
            conversation_id=conversation.id,
            user_id=conversation.user_id,
        )

    mock_conversation_repository.get.assert_awaited_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    mock_conversation_repository.lock_to_delete.assert_awaited_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    conversation_service.rollback.assert_awaited_once_with()
    # Nobody is told of a delete that didn't happen.
    deletions.announce.assert_not_awaited()
    conversation_service.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_archive_rolls_back_when_commit_fails(
    conversation_service: ConversationService,
    mock_conversation_repository: MagicMock,
    cancel_unsent: AsyncMock,
    deletions: MagicMock,
) -> None:
    """
    It should roll back when committing the archive fails.
    """

    conversation = ConversationFactory.build()

    mock_conversation_repository.get.return_value = conversation
    mock_conversation_repository.lock_to_delete.return_value = conversation

    conversation_service.commit = AsyncMock(
        side_effect=SQLAlchemyError(
            "Commit failed",
        ),
    )

    conversation_service.rollback = AsyncMock()

    with pytest.raises(DatabaseError):
        await conversation_service.archive(
            conversation_id=conversation.id,
            user_id=conversation.user_id,
        )

    mock_conversation_repository.lock_to_delete.assert_awaited_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    conversation_service.commit.assert_awaited_once_with()
    conversation_service.rollback.assert_awaited_once_with()
    # Nobody is told of a delete that didn't happen.
    deletions.announce.assert_not_awaited()
