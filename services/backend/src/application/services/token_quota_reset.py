"""
Manual quota reset (POST /admin/usage/users/{user_id}/reset, manage_settings):
zero a user's current daily and/or weekly window in user_token_quota_usage
and audit it (user_token_quota_resets: actor, window, tokens cleared), in
one transaction this service commits.

Only the counters change: llm_call_token_usage keeps every call, so the
usage history and per-query views are unchanged. A user locked out by the
quota can chat again from their next turn (TokenQuotaService reads the
counters at turn start).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.user import UserRepository
from adapters.persistence.sqlalchemy.repositories.user_token_quota_reset import (
    UserTokenQuotaResetRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    UserTokenQuotaUsageRepository,
)
from config.settings import get_settings
from core.exceptions.httpx import UserNotFoundError
from core.quota import QuotaWindow, window_start


@dataclass(frozen=True, slots=True)
class QuotaWindowReset:
    window: QuotaWindow
    window_start: date
    tokens_cleared: int


class TokenQuotaResetService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session = session
        self._clock = clock

    async def reset(
        self,
        *,
        user_id: str,
        windows: Iterable[QuotaWindow],
        actor_id: str,
        request_id: str | None,
    ) -> list[QuotaWindowReset]:
        """Zero the user's current windows; 404 for an unknown user."""

        if await UserRepository(session=self._session).get(user_id) is None:
            raise UserNotFoundError()
        now = self._clock()
        tz = get_settings().rate_limit.quota_timezone
        starts = {window: window_start(window, now, tz) for window in windows}
        cleared = await UserTokenQuotaUsageRepository(session=self._session).zero(
            user_id=user_id, starts=starts, now=now
        )
        audit = UserTokenQuotaResetRepository(session=self._session)
        resets = []
        for window, start in starts.items():
            await audit.add_audit(
                user_id=user_id,
                window=window,
                window_start=start,
                tokens_cleared=cleared[window],
                reset_by=actor_id,
                reset_at=now,
                request_id=request_id,
            )
            resets.append(
                QuotaWindowReset(window=window, window_start=start, tokens_cleared=cleared[window])
            )
        await self._session.commit()
        return resets
