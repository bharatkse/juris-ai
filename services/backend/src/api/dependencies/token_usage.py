"""
Dependencies for the token usage endpoints.
"""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.session import get_db_session
from api.dependencies.rate_limit import get_token_quota_service
from application.services.token_quota import TokenQuotaService
from application.services.token_quota_reset import TokenQuotaResetService
from application.services.token_usage_report import TokenUsageReportService


def get_token_usage_report_service(
    session: AsyncSession = Depends(get_db_session),
    token_quota: TokenQuotaService = Depends(get_token_quota_service),
) -> TokenUsageReportService:
    return TokenUsageReportService(session=session, token_quota=token_quota)


def get_token_quota_reset_service(
    session: AsyncSession = Depends(get_db_session),
) -> TokenQuotaResetService:
    return TokenQuotaResetService(session=session)
