"""
user_token_quota_resets: the audit of manual quota resets. Append-only:
rows are added, never updated or deleted here.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user_token_quota_reset import UserTokenQuotaReset
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.quota import QuotaWindow


class UserTokenQuotaResetRepository(BaseRepository[UserTokenQuotaReset]):
    _model = UserTokenQuotaReset

    def __init__(self, *, session: AsyncSession) -> None:
        super().__init__(session=session)

    async def add_audit(
        self,
        *,
        user_id: str,
        window: QuotaWindow,
        window_start: date,
        tokens_cleared: int,
        reset_by: str,
        reset_at: datetime,
        request_id: str | None,
    ) -> None:
        self._session.add(
            UserTokenQuotaReset(
                user_id=user_id,
                quota_window=window,
                window_start=window_start,
                tokens_cleared=tokens_cleared,
                reset_by=reset_by,
                reset_at=reset_at,
                request_id=request_id,
            )
        )
        await self.flush()
