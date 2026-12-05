"""
A turn that produced no answer is persisted with metadata answered=False
and left out of the history sent back to the model; answered turns, user
messages and older rows without the flag stay in.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.chat import ChatService
from core.enums import MessageRoleEnum
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.conversation_event import ConversationEventFactory

FAILED_TEXT = "The model provider is unavailable right now, so I couldn't finish this answer."


@pytest.mark.asyncio
async def test_unanswered_assistant_turns_are_not_sent_back_to_the_model(
    mock_async_session: AsyncMock,
    mock_conversation_service: MagicMock,
    mock_conversation_event_service: MagicMock,
    mock_orchestrator: MagicMock,
    mock_action_workflow_service: MagicMock,
    mock_usage_service: MagicMock,
    mock_conversation_summarization_service: MagicMock,
    mock_compliance_log_service: MagicMock,
) -> None:
    conversation = ConversationFactory.build(rolling_summary=None)
    events = [
        ConversationEventFactory.build(
            conversation_id=conversation.id, role=MessageRoleEnum.USER, content="q1"
        ),
        ConversationEventFactory.build(
            conversation_id=conversation.id,
            role=MessageRoleEnum.ASSISTANT,
            content=FAILED_TEXT,
            event_metadata={"answered": False, "termination_reason": "failed_llm"},
        ),
        ConversationEventFactory.build(
            conversation_id=conversation.id, role=MessageRoleEnum.USER, content="q2"
        ),
        ConversationEventFactory.build(
            conversation_id=conversation.id,
            role=MessageRoleEnum.ASSISTANT,
            content="A real answer.",
            event_metadata={"answered": True},
        ),
        ConversationEventFactory.build(
            conversation_id=conversation.id,
            role=MessageRoleEnum.ASSISTANT,
            content="An older answer with no flag.",
            event_metadata={},
        ),
    ]
    current = ConversationEventFactory.build(
        conversation_id=conversation.id, role=MessageRoleEnum.USER, content="q3"
    )
    mock_conversation_summarization_service.ensure_summarized = AsyncMock(return_value=conversation)
    mock_conversation_event_service.list = AsyncMock(return_value=[*events, current])

    service = ChatService(
        session=mock_async_session,
        conversation_service=mock_conversation_service,
        conversation_event_service=mock_conversation_event_service,
        orchestrator=mock_orchestrator,
        action_workflow_service=mock_action_workflow_service,
        usage_service=mock_usage_service,
        conversation_summarization_service=mock_conversation_summarization_service,
        compliance_log_service=mock_compliance_log_service,
    )
    service._retrieve_user_memory = AsyncMock(return_value=())  # type: ignore[method-assign]

    request = await service._build_chat_request(
        conversation=conversation,
        current_event_id=current.id,
        message="q3",
        request_id=current.request_id,
    )

    contents = [message.content for message in request.history]
    assert FAILED_TEXT not in contents
    assert contents == ["q1", "q2", "A real answer.", "An older answer with no flag."]
