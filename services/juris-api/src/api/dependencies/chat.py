"""
Chat service dependencies.
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.clients.llm.base import LLMClient
from adapters.persistence.sqlalchemy.repositories.agent_action import AgentActionRepository
from adapters.persistence.sqlalchemy.repositories.conversation import (
    ConversationRepository,
)
from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from adapters.persistence.sqlalchemy.session import get_db_session, session_factory
from agentic.orchestration.orchestrator import AIOrchestrator
from api.dependencies.action_workflow import get_action_workflow_service
from api.dependencies.compliance_log import get_compliance_log_service
from api.dependencies.llm import get_llm_client
from api.dependencies.rate_limit import get_token_quota_service
from api.dependencies.user_memory import (
    get_memory_extraction_scheduler,
    get_user_memory_service,
)
from application.services.action_workflow import ActionWorkflowService
from application.services.chat import ChatService
from application.services.compliance_log import ComplianceLogService
from application.services.conversation import ConversationService
from application.services.conversation_summarization import (
    ConversationSummarizationService,
)
from application.services.message import MessageService
from application.services.send_notes import SendNotes
from application.services.token_quota import TokenQuotaService
from application.services.user_memory import UserMemoryService
from application.services.user_memory_extraction import MemoryExtractionScheduler
from core.input_screening import InputScreenerProtocol

# ============================================================================
# Repositories
# ============================================================================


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


def get_message_repository(
    session: AsyncSession = Depends(
        get_db_session,
    ),
) -> MessageRepository:
    """
    Create a MessageRepository.
    """

    return MessageRepository(
        session=session,
    )


# ============================================================================
# Services
# ============================================================================


def get_conversation_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    repository: ConversationRepository = Depends(
        get_conversation_repository,
    ),
) -> ConversationService:
    """
    Create a ConversationService.
    """

    return ConversationService(
        session=session,
        repository=repository,
    )


def get_message_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    repository: MessageRepository = Depends(
        get_message_repository,
    ),
) -> MessageService:
    """
    Create a MessageService.
    """

    return MessageService(
        session=session,
        repository=repository,
        status_session_factory=session_factory,
    )


def get_conversation_summarization_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    message_service: MessageService = Depends(
        get_message_service,
    ),
    llm_client: LLMClient = Depends(
        get_llm_client,
    ),
) -> ConversationSummarizationService:
    """
    Create a ConversationSummarizationService.
    """

    return ConversationSummarizationService(
        session=session,
        message_service=message_service,
        llm_client=llm_client,
        summary_session_factory=session_factory,
    )


def get_ai_orchestrator(
    request: Request,
) -> AIOrchestrator:
    """
    Return the application-scoped AI orchestrator.

    The orchestrator is created during application startup with
    the configured LangGraph PostgreSQL checkpointer.
    """

    orchestrator: AIOrchestrator = request.app.state.ai_orchestrator

    return orchestrator


# ============================================================================
# Chat Service
# ============================================================================


def get_input_screener(
    request: Request,
) -> InputScreenerProtocol | None:
    """
    Return the application-scoped input guardrail (review S6), built once
    at startup (main.py's lifespan). None only when INPUT_GUARD_ENABLED is
    off; a missing attribute is a wiring bug and fails loudly.
    """

    screener: InputScreenerProtocol | None = request.app.state.input_guardrail

    return screener


def get_chat_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    conversation_service: ConversationService = Depends(
        get_conversation_service,
    ),
    message_service: MessageService = Depends(
        get_message_service,
    ),
    orchestrator: AIOrchestrator = Depends(
        get_ai_orchestrator,
    ),
    agent_action_workflow_service: ActionWorkflowService = Depends(
        get_action_workflow_service,
    ),
    token_quota: TokenQuotaService = Depends(
        get_token_quota_service,
    ),
    conversation_summarization_service: ConversationSummarizationService = Depends(
        get_conversation_summarization_service,
    ),
    compliance_log_service: ComplianceLogService = Depends(
        get_compliance_log_service,
    ),
    user_memory_service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
    memory_extraction_scheduler: MemoryExtractionScheduler = Depends(
        get_memory_extraction_scheduler,
    ),
    input_screener: InputScreenerProtocol | None = Depends(
        get_input_screener,
    ),
) -> ChatService:
    """
    Create a ChatService.
    """

    return ChatService(
        session=session,
        conversation_service=conversation_service,
        message_service=message_service,
        orchestrator=orchestrator,
        action_workflow_service=agent_action_workflow_service,
        token_quota=token_quota,
        conversation_summarization_service=conversation_summarization_service,
        compliance_log_service=compliance_log_service,
        user_memory_service=user_memory_service,
        memory_extraction_scheduler=memory_extraction_scheduler,
        input_screener=input_screener,
        send_notes=SendNotes(
            repository=AgentActionRepository(session=session),
            describe_message=orchestrator.describe_message,
        ),
    )
