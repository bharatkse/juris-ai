"""
Service fixtures.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.auth import AuthenticationService
from application.services.chat import ChatService
from application.services.conversation import ConversationService
from application.services.library import LibraryService
from application.services.message import MessageService
from application.services.user import UserService


@pytest.fixture
def user_service(
    mock_async_session: AsyncMock,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> UserService:
    """
    Create a user service.
    """

    return UserService(
        session=mock_async_session,
        repository=mock_user_repository,
        password_service=mock_password_service,
    )


@pytest.fixture
def conversation_service(
    mock_async_session: AsyncMock,
    mock_conversation_repository: MagicMock,
) -> ConversationService:
    """
    Return a conversation service.
    """

    return ConversationService(
        session=mock_async_session,
        repository=mock_conversation_repository,
    )


@pytest.fixture
def mock_action_workflow_service() -> MagicMock:
    service = MagicMock()

    service.prepare = AsyncMock()

    return service


@pytest.fixture
def mock_token_quota() -> MagicMock:
    service = MagicMock()

    service.request_token_quota = MagicMock(return_value=None)
    service.turn_warning = MagicMock(return_value=None)

    return service


@pytest.fixture
def mock_conversation_summarization_service() -> MagicMock:
    service = MagicMock()

    # Pass-through by default: no summarization side effects unless a
    # test explicitly overrides this.
    service.ensure_summarized = AsyncMock(side_effect=lambda *, conversation: conversation)

    return service


@pytest.fixture
def mock_compliance_log_service() -> MagicMock:
    service = MagicMock()

    service.record_request_received = AsyncMock()
    service.record_response_returned = AsyncMock()

    return service


@pytest.fixture
def chat_service(
    mock_async_session: AsyncMock,
    mock_conversation_service: MagicMock,
    mock_message_service: MagicMock,
    mock_orchestrator: MagicMock,
    mock_action_workflow_service: MagicMock,
    mock_token_quota: MagicMock,
    mock_conversation_summarization_service: MagicMock,
    mock_compliance_log_service: MagicMock,
) -> ChatService:
    """
    Return a chat service.
    """

    return ChatService(
        session=mock_async_session,
        conversation_service=mock_conversation_service,
        message_service=mock_message_service,
        orchestrator=mock_orchestrator,
        action_workflow_service=mock_action_workflow_service,
        token_quota=mock_token_quota,
        conversation_summarization_service=mock_conversation_summarization_service,
        compliance_log_service=mock_compliance_log_service,
    )


@pytest.fixture
def library_file_service(
    mock_async_session: AsyncMock,
    mock_document_repository: MagicMock,
    mock_storage_client: MagicMock,
) -> LibraryService:
    """
    Return an upload file service.
    """

    return LibraryService(
        session=mock_async_session,
        repository=mock_document_repository,
        storage=mock_storage_client,
    )


@pytest.fixture
def authentication_service(
    mock_async_session: AsyncMock,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> AuthenticationService:
    return AuthenticationService(
        session=mock_async_session,
        user_repository=mock_user_repository,
        password_service=mock_password_service,
        refresh_token_repository=AsyncMock(),
    )


@pytest.fixture
def mock_conversation_service() -> MagicMock:
    """
    Return a mocked conversation service.
    """

    return MagicMock(
        spec=ConversationService,
    )


@pytest.fixture
def mock_message_service() -> MagicMock:
    """
    Return a mocked conversation event service.
    """

    return MagicMock(
        spec=MessageService,
    )


@pytest.fixture
def mock_password_service() -> MagicMock:
    """
    Provide a mocked PasswordService.
    """

    service = MagicMock()
    service.verify_password = MagicMock()

    return service
