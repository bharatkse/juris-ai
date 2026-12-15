"""
Token usage reports: a user's own daily and weekly meters and today's
queries (GET /me/usage), and the admin views (per-user totals in a
window, one query's calls).

A query is one chat turn (request_id); its tokens are the SUM of its
calls in llm_call_token_usage. Per-user window totals come from the quota
counters (user_token_quota_usage), so they hold counted tokens only:
remote providers, not local Ollama.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
    QueryTokenUsage,
)
from adapters.persistence.sqlalchemy.repositories.user import UserRepository
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    UserTokenQuotaUsageRepository,
)
from application.services.token_quota import TokenQuotaService
from config.settings import get_settings
from core.exceptions.token_usage import TokenUsageQueryNotFoundError
from core.quota import QuotaStatus, QuotaWindow, window_start

# Most of today's queries GET /me/usage lists (newest first).
TODAY_QUERIES_LIMIT = 50


@dataclass(frozen=True, slots=True)
class MyTokenUsage:
    quota: QuotaStatus
    today_queries: list[QueryTokenUsage]
    today_query_count: int


@dataclass(frozen=True, slots=True)
class UserTokenTotal:
    user_id: str
    email: str | None
    role: str | None
    tokens_used: int
    limit: int | None


class TokenUsageReportService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        token_quota: TokenQuotaService,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session = session
        self._token_quota = token_quota
        self._clock = clock
        self._calls = LLMCallTokenUsageRepository(session=session)

    async def my_usage(self, *, user_id: str, role: str) -> MyTokenUsage:
        quota = await self._token_quota.status(user_id=user_id, roles=(role,))
        tz = get_settings().rate_limit.quota_timezone
        today = window_start("daily", self._clock(), tz)
        # Local midnight to midnight (a DST day isn't 24 h), in UTC as stored.
        start, end = (
            datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
            for day in (today, today + timedelta(days=1))
        )
        queries, count = await self._calls.queries_between(
            user_id=user_id,
            start=start,
            end=end,
            limit=TODAY_QUERIES_LIMIT,
        )
        return MyTokenUsage(quota=quota, today_queries=queries, today_query_count=count)

    async def users(
        self,
        *,
        window: QuotaWindow,
        day: date | None,
        offset: int,
        limit: int,
    ) -> tuple[date, list[UserTokenTotal], int]:
        """
        Every user's counted tokens in the window containing ``day``
        (default today), most used first; returns the window's start too.
        """

        tz = get_settings().rate_limit.quota_timezone
        moment = self._clock() if day is None else datetime.combine(day, time(hour=12), tzinfo=tz)
        start = window_start(window, moment, tz)
        totals, total = await UserTokenQuotaUsageRepository(session=self._session).users_in_window(
            window=window, window_start=start, offset=offset, limit=limit
        )
        users = await UserRepository(session=self._session).get_many([uid for uid, _ in totals])
        items = []
        for user_id, tokens in totals:
            user = users.get(user_id)
            role = user.role if user is not None else None
            items.append(
                UserTokenTotal(
                    user_id=user_id,
                    email=user.email if user is not None else None,
                    role=role,
                    tokens_used=tokens,
                    limit=self._token_quota.limit_for(
                        user_id=user_id, roles=(role,) if role is not None else ()
                    ).for_window(window),
                )
            )
        return start, items, total

    async def query_calls(
        self, *, request_id: str, offset: int, limit: int
    ) -> tuple[list[LLMCallTokenUsage], int]:
        """One query's calls, in order; 404 when it has none."""

        calls, total = await self._calls.calls_for_request(
            request_id=request_id, offset=offset, limit=limit
        )
        if total == 0:
            raise TokenUsageQueryNotFoundError(request_id=request_id)
        return calls, total
