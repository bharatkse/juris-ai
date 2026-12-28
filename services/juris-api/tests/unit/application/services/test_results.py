"""
Unit tests for ChatResult & ChatStreamChunk.
"""

from __future__ import annotations

from application.services.internal_dto.chat import ChatResultDTO
from application.services.internal_dto.stream import ChatStreamChunkDTO
from tests.builders.agentic.orchestrator import build_orchestrator_response
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.message import MessageFactory


def test_chat_result_stores_values() -> None:
    """
    It should store the chat result.
    """

    conversation = ConversationFactory.build()

    user_event = MessageFactory.build(
        conversation_id=conversation.id,
    )

    assistant_event = MessageFactory.build(
        conversation_id=conversation.id,
    )

    response = build_orchestrator_response(
        conversation_id=conversation.id,
        content="Legal answer",
    )

    result = ChatResultDTO(
        conversation=conversation,
        user_message=user_event,
        assistant_message=assistant_event,
        response=response,
    )

    assert result.conversation is conversation
    assert result.user_message is user_event
    assert result.assistant_message is assistant_event
    assert result.response is response


def test_chat_stream_chunk_stores_values() -> None:
    """
    It should store stream chunk values.
    """

    chunk = ChatStreamChunkDTO(
        content="Hello",
        is_final=True,
        metadata={
            "foo": "bar",
        },
    )

    assert chunk.content == "Hello"
    assert chunk.is_final is True
    assert chunk.metadata == {
        "foo": "bar",
    }
