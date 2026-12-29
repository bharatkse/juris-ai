"""
user_token_quota_usage: atomic per-window counters (INSERT ... ON CONFLICT
DO UPDATE tokens_used = tokens_used + excluded), so concurrent turns of one
user never lose an update.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user_token_quota_usage import UserTokenQuotaUsage
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from adapters.persistence.sqlalchemy.repositories.upsert import upsert_insert
from core.quota import QuotaWindow


@dataclass(frozen=True, slots=True)
class QuotaCounterKey:
    user_id: str
    window: QuotaWindow
    window_start: date


class UserTokenQuotaUsageRepository(BaseRepository[UserTokenQuotaUsage]):
    _model = UserTokenQuotaUsage

    def __init__(self, *, session: AsyncSession) -> None:
        super().__init__(session=session)

    async def add_tokens(self, increments: Mapping[QuotaCounterKey, int], *, now: datetime) -> None:
        """Add each key's tokens to its counter, creating it when missing."""

        values = [
            {
                "user_id": key.user_id,
                "quota_window": key.window,
                "window_start": key.window_start,
                "tokens_used": tokens,
                "updated_at": now,
            }
            for key, tokens in increments.items()
            if tokens > 0
        ]
        if not values:
            return
        statement = upsert_insert(self._session, UserTokenQuotaUsage).values(values)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["user_id", "quota_window", "window_start"],
                set_={
                    "tokens_used": UserTokenQuotaUsage.tokens_used + statement.excluded.tokens_used,
                    "updated_at": statement.excluded.updated_at,
                },
            )
        )

    async def used(
        self, *, user_id: str, starts: Mapping[QuotaWindow, date]
    ) -> dict[QuotaWindow, int]:
        """Tokens used in each given window (0 for a window with no counter yet)."""

        used: dict[QuotaWindow, int] = dict.fromkeys(starts, 0)
        rows = await self._session.execute(
            select(UserTokenQuotaUsage.quota_window, UserTokenQuotaUsage.tokens_used).where(
                UserTokenQuotaUsage.user_id == user_id,
                or_(
                    *[
                        (UserTokenQuotaUsage.quota_window == window)
                        & (UserTokenQuotaUsage.window_start == start)
                        for window, start in starts.items()
                    ]
                ),
            )
        )
        for window, tokens in rows.all():
            used[window] = int(tokens)
        return used

    async def zero(
        self, *, user_id: str, starts: Mapping[QuotaWindow, date], now: datetime
    ) -> dict[QuotaWindow, int]:
        """
        Set each given window's counter to 0 (a manual reset); returns the
        tokens each held (0 for a window with no counter). The rows are
        locked first, so a turn recording tokens meanwhile is either counted
        in what was cleared or added after the reset, never lost in between.
        """

        cleared: dict[QuotaWindow, int] = dict.fromkeys(starts, 0)
        for window, start in starts.items():
            condition = (
                (UserTokenQuotaUsage.user_id == user_id)
                & (UserTokenQuotaUsage.quota_window == window)
                & (UserTokenQuotaUsage.window_start == start)
            )
            tokens = await self._session.scalar(
                select(UserTokenQuotaUsage.tokens_used).where(condition).with_for_update()
            )
            if tokens is None:
                continue
            cleared[window] = int(tokens)
            await self._session.execute(
                update(UserTokenQuotaUsage).where(condition).values(tokens_used=0, updated_at=now)
            )
        return cleared

    async def users_in_window(
        self, *, window: QuotaWindow, window_start: date, offset: int, limit: int
    ) -> tuple[list[tuple[str, int]], int]:
        """Every user's tokens in one window, most used first."""

        condition = (UserTokenQuotaUsage.quota_window == window) & (
            UserTokenQuotaUsage.window_start == window_start
        )
        total = await self._session.scalar(
            select(func.count()).select_from(UserTokenQuotaUsage).where(condition)
        )
        rows = await self._session.execute(
            select(UserTokenQuotaUsage.user_id, UserTokenQuotaUsage.tokens_used)
            .where(condition)
            .order_by(UserTokenQuotaUsage.tokens_used.desc(), UserTokenQuotaUsage.user_id)
            .offset(offset)
            .limit(limit)
        )
        return [(user_id, int(tokens)) for user_id, tokens in rows.all()], int(total or 0)

    async def delete_before(self, cutoff: date) -> int:
        """Delete counters of windows that started before ``cutoff``; returns how many."""

        result = await self._session.execute(
            delete(UserTokenQuotaUsage).where(UserTokenQuotaUsage.window_start < cutoff)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def count_before(self, cutoff: date) -> int:
        total = await self._session.scalar(
            select(func.count())
            .select_from(UserTokenQuotaUsage)
            .where(UserTokenQuotaUsage.window_start < cutoff)
        )
        return int(total or 0)
