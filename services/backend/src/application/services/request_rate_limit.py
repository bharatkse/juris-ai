"""
Per-user request-rate limit: RATE_LIMIT_REQUESTS_PER_MINUTE chat requests a
minute (429 RATE_LIMIT_EXCEEDED), counted in user_request_rate_counters.
Token quotas are TokenQuotaService.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.user_request_rate_counter import (
    UserRequestRateCounterRepository,
)
from application.services.base import BaseService
from config.settings import get_settings
from core.exceptions.rate_limit import RateLimitExceededError

logger = get_logger(__name__)


class RequestRateLimiter(BaseService):
    def __init__(self, *, session: AsyncSession) -> None:
        super().__init__(session)
        self._repository = UserRequestRateCounterRepository(session=session)

    async def check(self, *, user_id: str) -> None:
        """
        Count this request in the user's minute and raise
        RateLimitExceededError past the limit. The count is committed at
        once, so an allowed request counts whether or not it succeeds.
        """

        settings = get_settings().rate_limit
        if not settings.RATE_LIMIT_ENABLED:
            return

        now = datetime.now(UTC)
        request_count = await self._repository.increment(
            user_id=user_id, window_start=now.replace(second=0, microsecond=0)
        )
        await self.commit()

        if request_count > settings.RATE_LIMIT_REQUESTS_PER_MINUTE:
            logger.warning(
                "Rate limit exceeded.",
                extra={
                    "operation": "enforce_usage_limits",
                    "user_id": user_id,
                    "request_count": request_count,
                    "limit": settings.RATE_LIMIT_REQUESTS_PER_MINUTE,
                },
            )
            raise RateLimitExceededError(
                limit=settings.RATE_LIMIT_REQUESTS_PER_MINUTE,
                retry_after_seconds=60 - now.second,
            )
