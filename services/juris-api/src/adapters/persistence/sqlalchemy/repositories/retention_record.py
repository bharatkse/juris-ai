"""retention_records: added in order, read in order."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.retention_record import RetentionRecord

# Of pg_advisory_xact_lock: "jurisret", any constant no one else uses.
_CHAIN_LOCK = 0x6A75726973726574
_BATCH = 500


class RetentionRecordRepository:
    def __init__(self, *, session: AsyncSession) -> None:
        self._session = session

    async def lock_chain(self) -> None:
        """One writer at a time, until its transaction ends."""

        await self._session.execute(select(func.pg_advisory_xact_lock(_CHAIN_LOCK)))

    async def last(self) -> RetentionRecord | None:
        found: RetentionRecord | None = await self._session.scalar(
            select(RetentionRecord).order_by(RetentionRecord.sequence.desc()).limit(1)
        )
        return found

    async def stream(self) -> AsyncIterator[RetentionRecord]:
        last = 0
        while True:
            records = (
                await self._session.scalars(
                    select(RetentionRecord)
                    .where(RetentionRecord.sequence > last)
                    .order_by(RetentionRecord.sequence)
                    .limit(_BATCH)
                )
            ).all()
            for record in records:
                last = record.sequence
                yield record
            if not records:
                return
