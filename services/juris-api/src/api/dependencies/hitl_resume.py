"""
HITL resume API dependencies.
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.clients.mcp.gateway_client import REASONS
from adapters.persistence.sqlalchemy.repositories.agent_action import (
    AgentActionRepository,
)
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from adapters.persistence.sqlalchemy.repositories.send_slot import SendSlotRepository
from adapters.persistence.sqlalchemy.session import get_db_session
from agentic.orchestration.orchestrator import AIOrchestrator
from api.dependencies.action_workflow import get_action_workflow_service
from api.dependencies.agent_action import get_agent_action_repository
from api.dependencies.approval import get_approval_repository
from api.dependencies.authorization import get_authorization_service
from api.dependencies.chat import get_message_service
from api.dependencies.compliance_log import get_compliance_log_service
from api.dependencies.mcp_gateway import get_connections
from api.dependencies.rate_limit import get_token_quota_service
from api.dependencies.user_memory import get_memory_extraction_scheduler
from application.authorization.service import AuthorizationService
from application.services.action_workflow import ActionWorkflowService
from application.services.compliance_log import ComplianceLogService
from application.services.hitl_resume import HitlResumeService
from application.services.message import MessageService
from application.services.send_confirmation import SendConfirmationService
from application.services.token_quota import TokenQuotaService
from application.services.user_memory_extraction import MemoryExtractionScheduler


def get_hitl_ai_orchestrator(
    request: Request,
) -> AIOrchestrator:
    """
    Return the application-scoped AI orchestrator.

    Duplicated (rather than imported) from api.dependencies.chat to
    avoid a chat.py <-> hitl_resume.py import cycle; both simply
    return request.app.state.ai_orchestrator.
    """

    orchestrator: AIOrchestrator = request.app.state.ai_orchestrator

    return orchestrator


def get_hitl_resume_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    agent_action_repository: AgentActionRepository = Depends(
        get_agent_action_repository,
    ),
    message_service: MessageService = Depends(
        get_message_service,
    ),
    orchestrator: AIOrchestrator = Depends(
        get_hitl_ai_orchestrator,
    ),
    action_workflow_service: ActionWorkflowService = Depends(
        get_action_workflow_service,
    ),
    authorization_service: AuthorizationService = Depends(
        get_authorization_service,
    ),
    memory_extraction_scheduler: MemoryExtractionScheduler = Depends(
        get_memory_extraction_scheduler,
    ),
    compliance_log_service: ComplianceLogService = Depends(
        get_compliance_log_service,
    ),
    token_quota: TokenQuotaService = Depends(get_token_quota_service),
) -> HitlResumeService:
    """
    Create the request-scoped HITL resume service.
    """

    return HitlResumeService(
        session=session,
        agent_action_repository=agent_action_repository,
        message_service=message_service,
        orchestrator=orchestrator,
        action_workflow_service=action_workflow_service,
        authorization_service=authorization_service,
        token_quota=token_quota,
        send_slots=SendSlotRepository(session=session),
        memory_extraction_scheduler=memory_extraction_scheduler,
        compliance_log_service=compliance_log_service,
    )


def get_send_confirmation_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    actions: AgentActionRepository = Depends(get_agent_action_repository),
    approvals: ApprovalRepository = Depends(get_approval_repository),
    authorization: AuthorizationService = Depends(get_authorization_service),
    resume: HitlResumeService = Depends(get_hitl_resume_service),
) -> SendConfirmationService:
    """
    Create the service that shows a vendor's question and passes the answer on.
    """

    return SendConfirmationService(
        session=session,
        approvals=approvals,
        actions=actions,
        send_slots=SendSlotRepository(session=session),
        questions=get_connections(request),
        routes=request.app.state.send_routes,
        resume=resume,
        authorization=authorization,
        reasons=REASONS,
    )
