"""
Two checks of what is stored.

``verify`` reads the whole chain: records changed, removed, inserted or
reordered; content whose key is gone without a record of its erasing; calls
without an outcome. It can't see records missing at the very end, unless it
is given a head that was kept elsewhere (an earlier run prints it, and the
gateway logs one for every call).

``check_keys`` tries the loaded keys on what is stored, for instance after
restoring a backup.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from juris_crypto import (
    GENESIS,
    CryptoError,
    KeyRing,
    UnknownKeyError,
    WrappedKey,
    chain_mac,
    check_key,
    mac_matches,
)
from sqlalchemy import and_, exists, func, select
from sqlalchemy.engine import Row, ScalarResult
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.audit.keys import AuditKeys
from mcp_gateway.audit.outbox import Outbox
from mcp_gateway.audit.records import Event, Kind, chained_fields, erased_id
from mcp_gateway.audit.sealing import index_entries, open_content
from mcp_gateway.audit.store import Head
from mcp_gateway.audit.tables import audit_record_index, audit_record_keys, audit_records

# Each may hold a whole call's arguments.
_BATCH = 100


@dataclass(slots=True)
class Verification:
    records: int = 0
    head: Head | None = None
    # Each one means that the audit can't be trusted from there on.
    problems: list[str] = field(default_factory=list)
    # Call IDs received long enough ago, with no outcome anywhere.
    unfinished: list[str] = field(default_factory=list)
    waiting_in_outbox: int = 0


async def verify(
    engine: AsyncEngine,
    chain: KeyRing,
    outbox: Outbox,
    *,
    now: datetime,
    unfinished_after: timedelta,
    expected_head: Head | None = None,
) -> Verification:
    result = Verification()
    # Before the database: a record replayed in between is then in both.
    waiting = {entry.record_id for entry in outbox.entries()}
    result.waiting_in_outbox = len(waiting)

    async with _snapshot(engine) as connection:
        found_head = await _verify_chain(connection, chain, result, expected_head)
        if expected_head is not None and not found_head:
            result.problems.append(
                f"record {expected_head.sequence}: missing, or not the one with the given MAC"
            )
        result.problems += await _keys_gone(connection)
        result.unfinished = [
            call_id
            for call_id in await _unfinished(connection, before=now - unfinished_after)
            if f"{call_id}.{Kind.FINISHED}" not in waiting
        ]
    return result


async def _verify_chain(
    connection: AsyncConnection, chain: KeyRing, result: Verification, expected: Head | None
) -> bool:
    """Whether the expected head was met."""

    previous, sequence, met = GENESIS, 0, False
    while True:
        rows = (
            await connection.execute(
                select(audit_records)
                .where(audit_records.c.sequence > sequence)
                .order_by(audit_records.c.sequence)
                .limit(_BATCH)
            )
        ).all()
        for row in rows:
            if row.sequence != sequence + 1:
                result.problems.append(f"records {sequence + 1} to {row.sequence - 1}: missing")
            elif row.previous_mac != previous:
                result.problems.append(f"record {row.sequence}: doesn't follow the one before it")
            try:
                if not mac_matches(_mac(row, chain), row.mac):
                    result.problems.append(f"record {row.sequence}: changed")
            except UnknownKeyError:
                result.problems.append(
                    f"record {row.sequence}: its chain key {row.chain_key_id!r} is not loaded"
                )
            if expected is not None and row.sequence == expected.sequence:
                met = mac_matches(expected.mac, row.mac)
            # Go on from what is stored, so that one change is reported once.
            previous, sequence = row.mac, row.sequence
            result.records += 1
        if not rows:
            result.head = Head(sequence, previous) if sequence else None
            return met


def _mac(row: Row[tuple[object, ...]], chain: KeyRing) -> bytes:
    return chain_mac(
        chain,
        key_id=row.chain_key_id,
        sequence=row.sequence,
        previous=row.previous_mac,
        fields=chained_fields(
            event=Event.from_row(row._mapping),
            recorded_at=row.recorded_at,
            content_dropped=row.content_dropped,
            content_version=row.content_version,
            ciphertext=row.ciphertext,
        ),
    )


async def _keys_gone(connection: AsyncConnection) -> list[str]:
    record, erased = audit_records.alias(), audit_records.alias()
    rows = await connection.execute(
        select(record.c.sequence)
        .where(
            record.c.ciphertext.is_not(None),
            ~exists().where(audit_record_keys.c.record_id == record.c.id),
            ~exists().where(erased.c.id == record.c.call_id + erased_id("")),
        )
        .order_by(record.c.sequence)
    )
    return [
        f"record {row[0]}: its data key is gone, and nothing says it was erased" for row in rows
    ]


async def _unfinished(connection: AsyncConnection, *, before: datetime) -> list[str]:
    received, finished = audit_records.alias(), audit_records.alias()
    rows: ScalarResult[str] = await connection.scalars(
        select(received.c.call_id)
        .where(
            received.c.kind == Kind.RECEIVED.value,
            received.c.received_at < before,
            ~exists().where(
                and_(
                    finished.c.call_id == received.c.call_id,
                    finished.c.kind == Kind.FINISHED.value,
                )
            ),
        )
        .order_by(received.c.sequence)
    )
    return list(rows)


async def check_keys(engine: AsyncEngine, keys: AuditKeys, outbox: Outbox) -> list[str]:
    """What the loaded keys don't open: nothing, if the list is empty."""

    problems: list[str] = []
    async with _snapshot(engine) as connection:
        problems += await _check_content_keys(connection, keys.content)
        problems += await _check_index_keys(connection, keys)
        problems += await _check_chain_keys(connection, keys.chain)
    _, _, unreadable = outbox.key_ids()
    if unreadable:
        problems.append(f"outbox: {unreadable} entries don't open")
    return problems


async def _check_content_keys(connection: AsyncConnection, ring: KeyRing) -> list[str]:
    """Every record's."""

    table = audit_record_keys
    failed: dict[str, int] = {}
    last = ""
    while True:
        rows = (
            await connection.execute(
                select(table)
                .where(table.c.record_id > last)
                .order_by(table.c.record_id)
                .limit(1000)
            )
        ).all()
        for row in rows:
            last = row.record_id
            try:
                check_key(
                    WrappedKey(row.key_id, row.wrapped_key), record_id=row.record_id, kek=ring
                )
            except CryptoError:
                failed[row.key_id] = failed.get(row.key_id, 0) + 1
        if not rows:
            break
    return [
        f"content key {key_id!r}: {'wrong key' if key_id in ring else 'not loaded'},"
        f" {count} records don't open"
        for key_id, count in failed.items()
    ]


async def _check_index_keys(connection: AsyncConnection, keys: AuditKeys) -> list[str]:
    """One record for each key: all its hashes are made again."""

    index = audit_record_index
    problems = []
    samples = await connection.execute(
        select(index.c.key_id, func.min(index.c.record_id)).group_by(index.c.key_id)
    )
    for sample in samples.all():
        key_id, record_id = str(sample[0]), str(sample[1])
        if key_id not in keys.index:
            problems.append(f"index key {key_id!r}: not loaded")
            continue
        row = (
            await connection.execute(
                select(audit_records, audit_record_keys.c.key_id, audit_record_keys.c.wrapped_key)
                .join(audit_record_keys, audit_record_keys.c.record_id == audit_records.c.id)
                .where(audit_records.c.id == record_id)
            )
        ).first()
        stored = await connection.execute(
            select(index.c.field, index.c.digest).where(
                index.c.record_id == record_id, index.c.key_id == key_id
            )
        )
        hashes = {(entry.field, entry.digest) for entry in stored}
        try:
            if row is None:
                raise CryptoError
            arguments = open_content(row._mapping, keys.content).get("arguments", {})
        except CryptoError:
            problems.append(f"index key {key_id!r}: can't be checked, its record doesn't open")
            continue
        only = KeyRing(purpose="index", keys=[(key_id, keys.index.get(key_id))])
        made = index_entries({name: arguments.get(name) for name, _ in hashes}, index_keys=only)
        if hashes != {(entry.field, entry.hash.digest) for entry in made}:
            problems.append(f"index key {key_id!r}: wrong key")
    return problems


async def _check_chain_keys(connection: AsyncConnection, ring: KeyRing) -> list[str]:
    """The newest record of each key; ``verify`` checks them all."""

    problems = []
    newest = select(func.max(audit_records.c.sequence)).group_by(audit_records.c.chain_key_id)
    rows = await connection.execute(
        select(audit_records).where(audit_records.c.sequence.in_(newest))
    )
    for row in rows.all():
        if row.chain_key_id not in ring:
            problems.append(f"chain key {row.chain_key_id!r}: not loaded")
        elif not mac_matches(_mac(row, ring), row.mac):
            problems.append(f"chain key {row.chain_key_id!r}: wrong key, or its record was changed")
    return problems


@asynccontextmanager
async def _snapshot(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One state of the database for all queries, however long they take."""

    async with engine.connect() as connection:
        await connection.execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        )
        yield connection
