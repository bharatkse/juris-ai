"""
What runs beside the sends, with the operator's role: letting go of questions
nobody answered, erasing vendors' details, changing the key, and deleting
every connection after a restore.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from juris_crypto import CryptoError, KeyRing, WrappedKey, check_key, rewrap
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.connections.budget import WINDOW
from mcp_gateway.connections.store import DATABASE_ERRORS, release_waiting
from mcp_gateway.connections.tables import (
    SEALED_TABLES,
    connection_flows,
    open_questions,
    vendor_connections,
    vendor_details,
    vendor_requests,
)
from mcp_gateway.sends.tables import OPEN, WAITING, approval_uses

logger = logging.getLogger(__name__)

# Google allows 30 days, and no vendor gets longer. That leaves time for a run that comes late.
DETAILS_KEPT_FOR = timedelta(days=21)
DETAILS_ALERT_AFTER = timedelta(days=23)
_TABLES = (vendor_connections, connection_flows, open_questions, vendor_details)


async def clean_up(engine: AsyncEngine) -> None:
    now = datetime.now(UTC)
    async with engine.begin() as connection:
        tokens: Sequence[str] = (
            await connection.scalars(
                delete(open_questions)
                .where(open_questions.c.expires_at <= now)
                .returning(open_questions.c.token_id)
            )
        ).all()
        # Nobody allowed them, so nothing was sent.
        await release_waiting(connection, list(tokens))
        await connection.execute(
            delete(connection_flows).where(connection_flows.c.expires_at <= now)
        )
        await connection.execute(
            delete(vendor_requests).where(vendor_requests.c.requested_at < now - WINDOW)
        )
        await connection.execute(
            delete(vendor_details).where(vendor_details.c.created_at < now - DETAILS_KEPT_FOR)
        )


async def details_overdue(engine: AsyncEngine, integration: str | None = None) -> bool | None:
    """Of one integration or of all. None if it can't be read."""

    try:
        async with engine.connect() as connection:
            stmt = select(func.min(vendor_details.c.created_at))
            if integration is not None:
                stmt = stmt.where(vendor_details.c.integration == integration)
            oldest = await connection.scalar(stmt)
    except DATABASE_ERRORS:
        return None
    return oldest is not None and oldest < datetime.now(UTC) - DETAILS_ALERT_AFTER


async def keep_clean(engine: AsyncEngine, *, interval_s: float) -> None:
    """For as long as the gateway runs."""

    while True:
        try:
            await clean_up(engine)
        except Exception as exc:
            logger.warning(
                "connections_cleanup_failed", extra={"fields": {"error_type": type(exc).__name__}}
            )
            if await details_overdue(engine) is not False:
                logger.error("vendor_details_overdue")
        await asyncio.sleep(interval_s)


async def forget_everything(engine: AsyncEngine, *, dry_run: bool) -> dict[str, int]:
    """
    Deletes all connections and whatever belongs to them, and says how many
    rows of each. For a restored database: its tokens may be of users who
    have disconnected since. No vendor is told. Emails that waited for an
    answer count as "may have been sent" from then on.
    """

    counts: dict[str, int] = {}
    async with engine.begin() as connection:
        for table in _TABLES:
            counts[table.name] = (
                await connection.scalar(select(func.count()).select_from(table)) or 0
            )
        if not dry_run:
            stmt = select(open_questions.c.token_id)
            tokens: Sequence[str] = (await connection.scalars(stmt)).all()
            for table in _TABLES:
                await connection.execute(delete(table))
            # Not released: the user may have allowed them after the backup.
            await connection.execute(
                update(approval_uses)
                .where(approval_uses.c.token_id.in_(tokens), approval_uses.c.state == WAITING)
                .values(state=OPEN)
            )
    return counts


@dataclass(slots=True)
class KeyReport:
    rewrapped: int = 0
    # Table and record of what the loaded keys don't open.
    failed: list[str] = field(default_factory=list)
    # Old keys still in use.
    in_use: Counter[str] = field(default_factory=Counter)


async def rotate_keys(engine: AsyncEngine, keys: KeyRing) -> KeyReport:
    """To the active key. Safe to run again, and while the gateway runs."""

    report = KeyReport()
    for table, id_column in SEALED_TABLES:
        async with engine.begin() as connection:
            rows = (
                await connection.execute(
                    select(id_column.label("id"), table.c.key_id, table.c.wrapped_key)
                    .where(table.c.key_id.is_not(None), table.c.key_id != keys.active_id)
                    .with_for_update()
                )
            ).all()
            for row in rows:
                try:
                    new = rewrap(
                        WrappedKey(row.key_id, row.wrapped_key),
                        record_id=f"{table.name}:{row.id}",
                        kek=keys,
                    )
                except CryptoError:
                    report.failed.append(f"{table.name}:{row.id}")
                    report.in_use[row.key_id] += 1
                    continue
                await connection.execute(
                    update(table)
                    .where(id_column == row.id)
                    .values(key_id=new.key_id, wrapped_key=new.wrapped)
                )
                report.rewrapped += 1
    return report


async def check_keys(engine: AsyncEngine, keys: KeyRing) -> KeyReport:
    """Whether the loaded keys open every record. Changes nothing."""

    report = KeyReport()
    async with engine.connect() as connection:
        for table, id_column in SEALED_TABLES:
            rows = await connection.execute(
                select(id_column.label("id"), table.c.key_id, table.c.wrapped_key).where(
                    table.c.key_id.is_not(None)
                )
            )
            for row in rows:
                report.in_use[row.key_id] += 1
                try:
                    check_key(
                        WrappedKey(row.key_id, row.wrapped_key),
                        record_id=f"{table.name}:{row.id}",
                        kek=keys,
                    )
                except CryptoError:
                    report.failed.append(f"{table.name}:{row.id}")
    return report
