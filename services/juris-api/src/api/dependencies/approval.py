"""
Approval API dependencies.
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from adapters.persistence.sqlalchemy.session import get_db_session
from api.dependencies.compliance_log import get_compliance_log_service
from api.dependencies.mcp_gateway import get_gmail_connections
from application.services.approval_draft import ApprovalDraftService
from application.services.approval_lifecycle import ApprovalLifecycleService
from application.services.approval_state import ApprovalStateService
from application.services.compliance_log import ComplianceLogService


def get_approval_repository(
    session: AsyncSession = Depends(
        get_db_session,
    ),
) -> ApprovalRepository:
    """
    Create an approval repository.
    """

    return ApprovalRepository(
        session=session,
    )


def get_approval_state_service(
    repository: ApprovalRepository = Depends(
        get_approval_repository,
    ),
) -> ApprovalStateService:
    """
    Create the service that reads approval states.
    """

    return ApprovalStateService(repository=repository)


def get_approval_draft_service(
    request: Request,
    repository: ApprovalRepository = Depends(get_approval_repository),
) -> ApprovalDraftService:
    """
    Create the service that shows and checks the message of an approval.
    """

    return ApprovalDraftService(
        repository=repository,
        routes=request.app.state.send_routes,
        accounts=get_gmail_connections(request),
    )


def get_approval_lifecycle_service(
    session: AsyncSession = Depends(
        get_db_session,
    ),
    repository: ApprovalRepository = Depends(
        get_approval_repository,
    ),
    compliance_log_service: ComplianceLogService = Depends(
        get_compliance_log_service,
    ),
    drafts: ApprovalDraftService = Depends(get_approval_draft_service),
) -> ApprovalLifecycleService:
    """
    Create the approval lifecycle service.
    """

    return ApprovalLifecycleService(
        session=session,
        repository=repository,
        compliance_log_service=compliance_log_service,
        drafts=drafts,
    )
