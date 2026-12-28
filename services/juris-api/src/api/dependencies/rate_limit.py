"""
Rate limit / token quota dependencies.
"""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import get_db_session, session_factory
from api.dependencies.auth import get_current_user
from application.services.request_rate_limit import RequestRateLimiter
from application.services.token_quota import TokenQuotaService
from core.quota import QuotaStatus


def get_token_quota_service() -> TokenQuotaService:
    """TokenQuotaService reading counters on sessions of its own."""

    return TokenQuotaService(session_factory=session_factory)


def get_request_rate_limiter(
    session: AsyncSession = Depends(get_db_session),
) -> RequestRateLimiter:
    return RequestRateLimiter(session=session)


async def enforce_usage_limits(
    current_user: User = Depends(get_current_user),
    rate_limiter: RequestRateLimiter = Depends(get_request_rate_limiter),
    token_quota: TokenQuotaService = Depends(get_token_quota_service),
) -> QuotaStatus | None:
    """
    Before a chat turn starts: the per-minute request-rate limit (429
    RATE_LIMIT_EXCEEDED), then the daily and weekly token quotas (429
    USAGE_LIMIT_REACHED, before any LLM call). Returns the quota status
    read, which the turn's usage_warning builds on; None when no quota
    applies.

    Depends on get_current_user, so this must be listed after
    current_user in an endpoint's dependency list.
    """

    await rate_limiter.check(user_id=current_user.id)
    return await token_quota.check(user_id=current_user.id, roles=(current_user.role,))
