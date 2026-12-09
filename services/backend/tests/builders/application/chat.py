"""
Builders for chat service models.
"""

from __future__ import annotations

from typing import Any

from application.services.internal_dto.chat import ChatResultDTO
from application.services.internal_dto.stream import ChatStreamChunkDTO
from core.enums import MessageRoleEnum
from tests.builders.agentic.orchestrator import build_orchestrator_response
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.message import MessageFactory


def build_chat_result(
    *,
    conversation=None,
    response=None,
    user_event=None,
    assistant_event=None,
) -> ChatResultDTO:
    conversation = conversation or ConversationFactory.build()

    response = response or build_orchestrator_response(
        conversation_id=conversation.id,
        content="Hello!",
    )

    user_event = user_event or MessageFactory.build(
        conversation_id=conversation.id,
        role=MessageRoleEnum.USER,
        content="Hello",
    )

    assistant_event = assistant_event or MessageFactory.build(
        conversation_id=conversation.id,
        role=MessageRoleEnum.ASSISTANT,
        content="Hello!",
        parent_message_id=user_event.id,
    )

    return ChatResultDTO(
        conversation=conversation,
        user_message=user_event,
        assistant_message=assistant_event,
        response=response,
    )


def build_chat_stream_chunk(
    **kwargs: Any,
) -> ChatStreamChunkDTO:
    """
    Build a ChatStreamChunk.
    """

    data: dict[str, Any] = {
        "content": "Hello",
        "is_final": False,
        "response": None,
        "metadata": {},
    }

    data.update(kwargs)

    return ChatStreamChunkDTO(
        **data,
    )
