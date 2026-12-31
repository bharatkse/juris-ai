"""
Adds records to the chain in Postgres.

One writer at a time holds the chain's lock, across all gateway processes,
and only for the insert: a record arrives here already encrypted, and nothing
waits for a server while the lock is held.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from typing import Any

from juris_crypto import GENESIS, KeyRing, chain_mac
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from mcp_gateway.audit.records import Event, Record, erased_id
from mcp_gateway.audit.tables import audit_record_index, audit_record_keys, audit_records

logger = logging.getLogger(__name__)

# Of pg_advisory_xact_lock: "mcpgwaud", any constant no one else uses.
_CHAIN_LOCK = 0x6D63706777617564


class StoreUnavailableError(Exception):
    """The record was not saved, or nobody can say: saving it again is safe."""


@dataclass(frozen=True, slots=True)
class Head:
    """The end of the chain after an insert. Logged, so a cut-off end shows."""

    sequence: int
    mac: bytes


def create_audit_engine(url: str, *, timeout_s: float, pool_size: int = 5) -> AsyncEngine:
    milliseconds = str(max(1, int(timeout_s * 1000)))
    return create_async_engine(
        url,
        # An error or an echo must never show a value.
        hide_parameters=True,
        pool_size=pool_size,
        max_overflow=0,
        pool_timeout=timeout_s,
        pool_pre_ping=True,
        connect_args={
            "timeout": timeout_s,
            "server_settings": {
                "application_name": "mcp-gateway-audit",
                "lock_timeout": milliseconds,
                "statement_timeout": milliseconds,
                # A process that hangs must not keep the chain's lock.
                "idle_in_transaction_session_timeout": milliseconds,
            },
        },
    )


async def append(
    connection: AsyncConnection,
    record: Record,
    *,
    chain: KeyRing,
    retention: timedelta,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Head | None:
    """
    Insert a record at the end of the chain, in the caller's transaction,
    which must commit at once. None if it is already there.

    A record that arrives after its content was due to be erased is stored
    without it, and so is one whose call was erased under a shorter period.
    """

    await connection.execute(select(func.pg_advisory_xact_lock(_CHAIN_LOCK)))
    columns = audit_records.c
    erased = erased_id(record.event.call_id)
    present: set[str] = set(
        await connection.scalars(
            select(columns.id).where(columns.id.in_([record.event.id, erased]))
        )
    )
    if record.event.id in present:
        return None

    last = (
        await connection.execute(
            select(columns.sequence, columns.mac).order_by(columns.sequence.desc()).limit(1)
        )
    ).first()
    sequence = last.sequence + 1 if last else 1
    previous = last.mac if last else GENESIS
    recorded_at = clock()
    if erased in present or record.event.received_at < recorded_at - retention:
        record = record.without_content()
    mac = chain_mac(
        chain,
        key_id=chain.active_id,
        sequence=sequence,
        previous=previous,
        fields=record.chained_fields(recorded_at=recorded_at),
    )

    event: dict[str, Any] = {
        field.name: getattr(record.event, field.name) for field in fields(Event)
    }
    content = record.content
    await connection.execute(
        insert(audit_records).values(
            **{**event, "kind": record.event.kind.value},
            sequence=sequence,
            recorded_at=recorded_at,
            ciphertext=content.ciphertext if content else None,
            content_version=content.version if content else None,
            content_dropped=record.content_dropped,
            chain_key_id=chain.active_id,
            previous_mac=previous,
            mac=mac,
        )
    )
    if content is not None:
        await connection.execute(
            insert(audit_record_keys).values(
                record_id=record.event.id,
                key_id=content.key.key_id,
                wrapped_key=content.key.wrapped,
            )
        )
    if record.index:
        await connection.execute(
            insert(audit_record_index),
            [
                {
                    "record_id": record.event.id,
                    "field": entry.field,
                    "digest": entry.hash.digest,
                    "key_id": entry.hash.key_id,
                }
                for entry in record.index
            ],
        )
    return Head(sequence=sequence, mac=mac)


class AuditStore:
    def __init__(
        self, *, engine: AsyncEngine, chain: KeyRing, retention: timedelta, timeout_s: float
    ) -> None:
        self._engine = engine
        self._chain = chain
        self._retention = retention
        self._timeout_s = timeout_s

    async def save(self, record: Record) -> Head | None:
        """None if it was saved before. StoreUnavailableError within the time limit."""

        try:
            async with asyncio.timeout(self._timeout_s):
                async with self._engine.begin() as connection:
                    return await append(
                        connection, record, chain=self._chain, retention=self._retention
                    )
        # Whatever it is: a server that is starting up or full raises the
        # driver's own errors, and none of them may hide a call's outcome.
        except Exception as exc:
            logger.warning(
                "The audit database did not save a record.",
                extra={"fields": {"error_type": type(exc).__name__}},
            )
            raise StoreUnavailableError from None

    async def close(self) -> None:
        await self._engine.dispose()
