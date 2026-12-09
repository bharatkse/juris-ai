"""
Chat service result models.
"""

from __future__ import annotations

from dataclasses import dataclass

from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.message import Message
from agentic.orchestration.schemas.response import ApprovalResponse, OrchestratorResponse


@dataclass(
    frozen=True,
    slots=True,
)
class ChatResultDTO:
    """
    Result returned by ChatService.
    """

    conversation: Conversation

    user_message: Message

    response: OrchestratorResponse

    assistant_message: Message | None = None

    approval: ApprovalResponse | None = None
