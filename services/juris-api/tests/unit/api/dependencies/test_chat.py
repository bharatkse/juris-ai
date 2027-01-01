"""
Unit tests for chat dependencies.
"""

from __future__ import annotations

from unittest.mock import ANY, MagicMock, patch

from adapters.persistence.sqlalchemy.repositories.conversation import (
    ConversationRepository,
)
from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from api.dependencies.chat import (
    get_chat_service,
    get_conversation_repository,
    get_message_repository,
)


def test_get_conversation_repository() -> None:
    """
    It should create a conversation repository.
    """

    session = MagicMock()

    repository = get_conversation_repository(
        session=session,
    )

    assert isinstance(
        repository,
        ConversationRepository,
    )

    assert repository._session is session


def test_get_message_repository() -> None:
    """
    It should create a message repository.
    """

    session = MagicMock()

    repository = get_message_repository(
        session=session,
    )

    assert isinstance(
        repository,
        MessageRepository,
    )

    assert repository._session is session


@patch("api.dependencies.chat.ChatService")
def test_get_chat_service(
    mock_chat_service: MagicMock,
) -> None:
    """
    It should create a chat service with all required dependencies.
    """

    session = MagicMock()
    conversation_service = MagicMock()
    message_service = MagicMock()
    orchestrator = MagicMock()
    action_workflow_service = MagicMock()
    token_quota = MagicMock()
    conversation_summarization_service = MagicMock()
    compliance_log_service = MagicMock()
    user_memory_service = MagicMock()
    memory_extraction_scheduler = MagicMock()
    input_screener = MagicMock()

    service = MagicMock()

    mock_chat_service.return_value = service

    result = get_chat_service(
        session=session,
        conversation_service=conversation_service,
        message_service=message_service,
        orchestrator=orchestrator,
        agent_action_workflow_service=action_workflow_service,
        token_quota=token_quota,
        conversation_summarization_service=conversation_summarization_service,
        compliance_log_service=compliance_log_service,
        user_memory_service=user_memory_service,
        memory_extraction_scheduler=memory_extraction_scheduler,
        input_screener=input_screener,
    )

    assert result is service

    mock_chat_service.assert_called_once_with(
        session=session,
        conversation_service=conversation_service,
        message_service=message_service,
        orchestrator=orchestrator,
        action_workflow_service=action_workflow_service,
        token_quota=token_quota,
        conversation_summarization_service=conversation_summarization_service,
        compliance_log_service=compliance_log_service,
        user_memory_service=user_memory_service,
        memory_extraction_scheduler=memory_extraction_scheduler,
        input_screener=input_screener,
        send_notes=ANY,
    )
