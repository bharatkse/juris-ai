"""
user_request_rate_counters: atomic per-minute request counts (INSERT ...
ON CONFLICT DO UPDATE), so concurrent requests from one user each count.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user_request_rate_counter import (
    UserRequestRateCounter,
)
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from adapters.persistence.sqlalchemy.repositories.upsert import upsert_insert


class UserRequestRateCounterRepository(BaseRepository[UserRequestRateCounter]):
    _model = UserRequestRateCounter

    def __init__(self, *, session: AsyncSession) -> None:
        super().__init__(session=session)

    async def increment(self, *, user_id: str, window_start: datetime) -> int:
        """Count one request in the user's minute; returns the minute's count."""

        statement = upsert_insert(self._session, UserRequestRateCounter).values(
            user_id=user_id, window_start=window_start, request_count=1
        )
        upsert = statement.on_conflict_do_update(
            index_elements=["user_id", "window_start"],
            set_={"request_count": UserRequestRateCounter.request_count + 1},
        ).returning(UserRequestRateCounter.request_count)
        return int((await self._session.execute(upsert)).scalar_one())

    async def delete_before(self, cutoff: datetime) -> int:
        """Delete minutes before ``cutoff``; returns how many."""

        result = await self._session.execute(
            delete(UserRequestRateCounter).where(UserRequestRateCounter.window_start < cutoff)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def count_before(self, cutoff: datetime) -> int:
        total = await self._session.scalar(
            select(func.count())
            .select_from(UserRequestRateCounter)
            .where(UserRequestRateCounter.window_start < cutoff)
        )
        return int(total or 0)
