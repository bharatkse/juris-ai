"""
What follows a key change (README.md, "Changing a key"): moves stored
records to the active content and index key, and says which old keys are
still needed. Ciphertexts and the chain stay as they are, so an old chain key
is needed for as long as its records are.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from juris_crypto import CryptoError, KeyRing, WrappedKey, rewrap
from sqlalchemy import and_, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.keys import AuditKeys
from mcp_gateway.audit.outbox import Outbox
from mcp_gateway.audit.sealing import index_entries, open_content
from mcp_gateway.audit.tables import audit_record_index, audit_record_keys, audit_records

_BATCH = 200


@dataclass(slots=True)
class RotationReport:
    rewrapped: int = 0
    reindexed: int = 0
    # Records that the loaded keys don't open. They stay as they are.
    failed: list[str] = field(default_factory=list)
    # Old keys still in use after the run, with how many records use each.
    content_in_use: Counter[str] = field(default_factory=Counter)
    index_in_use: Counter[str] = field(default_factory=Counter)
    chain_in_use: Counter[str] = field(default_factory=Counter)
    outbox_unreadable: int = 0


async def rotate(engine: AsyncEngine, keys: AuditKeys, outbox: Outbox) -> RotationReport:
    """Safe to run again, and while the gateway runs with the new keys."""

    report = RotationReport()
    # The index first: it needs the content, whichever key that is under.
    await _reindex(engine, keys, report)
    await _rewrap(engine, keys, report)

    # The outbox before the database: a record that is replayed in between is
    # then counted twice, never missed.
    content, index, report.outbox_unreadable = outbox.key_ids()
    for used, column, ring, target in (
        (content, audit_record_keys.c.key_id, keys.content, report.content_in_use),
        (index, audit_record_index.c.key_id, keys.index, report.index_in_use),
        (Counter[str](), audit_records.c.chain_key_id, keys.chain, report.chain_in_use),
    ):
        async with engine.connect() as connection:
            rows = await connection.execute(select(column, func.count()).group_by(column))
            used.update({row[0]: row[1] for row in rows})
        target.update({key_id: n for key_id, n in used.items() if key_id != ring.active_id})
    return report


async def _rewrap(engine: AsyncEngine, keys: AuditKeys, report: RotationReport) -> None:
    table = audit_record_keys
    last = ""
    while True:
        async with engine.begin() as connection:
            rows = (
                await connection.execute(
                    select(table)
                    .where(table.c.key_id != keys.content.active_id, table.c.record_id > last)
                    .order_by(table.c.record_id)
                    .limit(_BATCH)
                    .with_for_update()
                )
            ).all()
            for row in rows:
                last = row.record_id
                old = WrappedKey(row.key_id, row.wrapped_key)
                try:
                    new = rewrap(old, record_id=row.record_id, kek=keys.content)
                except CryptoError:
                    report.failed.append(row.record_id)
                    continue
                await connection.execute(
                    update(table)
                    .where(table.c.record_id == row.record_id)
                    .values(key_id=new.key_id, wrapped_key=new.wrapped)
                )
                report.rewrapped += 1
        if len(rows) < _BATCH:
            return


async def _reindex(engine: AsyncEngine, keys: AuditKeys, report: RotationReport) -> None:
    last = ""
    while True:
        async with engine.connect() as connection:
            ids: Sequence[str] = (
                await connection.scalars(
                    select(audit_record_index.c.record_id)
                    .where(
                        audit_record_index.c.key_id != keys.index.active_id,
                        audit_record_index.c.record_id > last,
                    )
                    .distinct()
                    .order_by(audit_record_index.c.record_id)
                    .limit(_BATCH)
                )
            ).all()
        for record_id in ids:
            last = record_id
            await _reindex_one(engine, keys, record_id, report)
        if len(ids) < _BATCH:
            return


async def _reindex_one(
    engine: AsyncEngine, keys: AuditKeys, record_id: str, report: RotationReport
) -> None:
    old = and_(
        audit_record_index.c.record_id == record_id,
        audit_record_index.c.key_id != keys.index.active_id,
    )
    async with engine.begin() as connection:
        # Holding the key's row keeps the eraser out until this commits, so
        # hashes never come back after it.
        row = (
            await connection.execute(
                select(audit_records, audit_record_keys.c.key_id, audit_record_keys.c.wrapped_key)
                .join(audit_record_keys, audit_record_keys.c.record_id == audit_records.c.id)
                .where(audit_records.c.id == record_id)
                .with_for_update(of=audit_record_keys)
            )
        ).first()
        if row is None:
            return  # erased meanwhile
        fields: Sequence[str] = (
            await connection.scalars(select(audit_record_index.c.field).where(old).distinct())
        ).all()
        try:
            content = open_content(row._mapping, keys.content)
        except CryptoError:
            report.failed.append(record_id)
            return
        arguments = content.get("arguments", {})
        entries = _entries({name: arguments.get(name) for name in fields}, keys.index)
        await connection.execute(delete(audit_record_index).where(old))
        if entries:
            await connection.execute(
                insert(audit_record_index),
                [{"record_id": record_id, **entry} for entry in entries],
            )
        report.reindexed += 1


def _entries(recipients: Mapping[str, object], ring: KeyRing) -> list[dict[str, object]]:
    return [
        {"field": entry.field, "digest": entry.hash.digest, "key_id": entry.hash.key_id}
        for entry in index_entries(recipients, index_keys=ring)
    ]
