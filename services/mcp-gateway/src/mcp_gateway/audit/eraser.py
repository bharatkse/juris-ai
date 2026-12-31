"""
Erases what a call carried once its time is up, counted from when the call
was received: the data keys and recipient hashes of all its records, in one
transaction that also adds a record saying so. Without its data key a
record's ciphertext can't be read any more, so the record itself, and the
chain, stay as they are.

Copies in the outbox are rewritten without content. A record that arrives
later is stored without it (store.py). A database restored from a backup is
erased again at the next run; the backup itself keeps what it has.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from juris_crypto import KeyRing
from sqlalchemy import delete, func, select, union
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.outbox import Outbox
from mcp_gateway.audit.records import Event, Kind, Record, erased_id
from mcp_gateway.audit.store import append
from mcp_gateway.audit.tables import audit_record_index, audit_record_keys, audit_records

logger = logging.getLogger(__name__)

_BATCH = 200
_RETRY_S = 60.0
# Without a complete run for this long, no period is reported.
_TRUSTED_FOR = timedelta(days=1)


class Eraser:
    """Safe in several gateway processes: a call is erased by one of them."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        chain: KeyRing,
        outbox: Outbox,
        retention: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._chain = chain
        self._outbox = outbox
        self._retention = retention
        self._clock = clock
        self._completed_at: datetime | None = None

    @property
    def retention_days(self) -> int | None:
        """How long content is kept. None while erasing doesn't work."""

        completed = self._completed_at
        if completed is None or self._clock() - completed > _TRUSTED_FOR:
            return None
        return self._retention.days

    async def run(self, *, interval_s: float) -> None:
        while True:
            try:
                complete = await self.erase_due()
            except Exception as exc:
                logger.error("audit_erase_failed", extra={"fields": {"error": type(exc).__name__}})
                complete = False
            await asyncio.sleep(interval_s if complete else min(interval_s, _RETRY_S))

    async def erase_due(self) -> bool:
        """Whether everything that was due is gone."""

        started = self._clock()
        cutoff = started - self._retention
        # First, because it needs no database.
        outbox_done = await self._erase_outbox(cutoff)

        erased = 0
        while calls := await self._due(cutoff):
            for call_id, received_at, user_id in calls:
                erased += await self._erase(call_id, received_at, user_id)
        if erased:
            logger.info("audit_content_erased", extra={"fields": {"calls": erased}})
        if outbox_done:
            self._completed_at = started
        return outbox_done

    async def _erase_outbox(self, cutoff: datetime) -> bool:
        failed = await asyncio.to_thread(self._outbox.drop_content, before=cutoff)
        if failed:
            logger.error("audit_outbox_not_erased", extra={"fields": {"entries": failed}})
        return not failed

    async def _due(self, cutoff: datetime) -> list[tuple[str, datetime, str]]:
        with_content = union(
            select(audit_record_keys.c.record_id), select(audit_record_index.c.record_id)
        ).subquery()
        columns = audit_records.c
        async with self._engine.connect() as connection:
            found = await connection.execute(
                select(columns.call_id, columns.received_at, func.min(columns.user_id))
                .join(with_content, with_content.c.record_id == columns.id)
                .where(columns.received_at < cutoff)
                .group_by(columns.call_id, columns.received_at)
                .order_by(columns.received_at, columns.call_id)
                .limit(_BATCH)
            )
            return [(row[0], row[1], row[2]) for row in found]

    async def _erase(self, call_id: str, received_at: datetime, user_id: str) -> bool:
        """False if another process did it."""

        records = select(audit_records.c.id).where(audit_records.c.call_id == call_id)
        async with self._engine.begin() as connection:
            removed = 0
            # The keys first: rotation holds a key's row while it changes the
            # index (rotate.py).
            for table in (audit_record_keys, audit_record_index):
                result = await connection.execute(
                    delete(table).where(table.c.record_id.in_(records))
                )
                removed += result.rowcount
            if not removed:
                return False
            # Last, so that the chain's lock is held only for the insert. The
            # record is there already if a backup brought the content back.
            await append(
                connection,
                Record(
                    Event(
                        id=erased_id(call_id),
                        kind=Kind.ERASED,
                        call_id=call_id,
                        occurred_at=self._clock(),
                        received_at=received_at,
                        user_id=user_id,
                        reason="retention",
                    )
                ),
                chain=self._chain,
                retention=self._retention,
            )
        return True
