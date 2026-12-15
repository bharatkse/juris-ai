"""
Chat service result models.
"""

from __future__ import annotations

from dataclasses import dataclass

from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.message import Message
from agentic.orchestration.schemas.response import ApprovalResponse, OrchestratorResponse
from core.quota import QuotaWindowStatus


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

    # Set when the turn left the user at 80% or more of a token quota
    # window (TokenQuotaService.turn_warning()).
    usage_warning: QuotaWindowStatus | None = None
