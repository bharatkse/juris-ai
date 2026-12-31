"""
The record of what was removed or rewritten for good: one chained row for each
purged conversation and each conversion of old compliance hashes, added in the
same transaction, so neither happens without the other.

Changing, removing or reordering a row breaks the chain for anyone without its
key. Rows missing at the very end don't show, unless a head kept elsewhere is
compared (`make retention-verify HEAD=...`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from juris_crypto import GENESIS, KeyRing, UnknownKeyError, Value, chain_mac, mac_matches
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.retention_record import RetentionRecord
from adapters.persistence.sqlalchemy.repositories.retention_record import (
    RetentionRecordRepository,
)
from core.enums import RetentionRecordKindEnum
from core.utils.datetime import utcnow


@dataclass(slots=True)
class RetentionVerification:
    records: int = 0
    # (sequence, mac) of the last row.
    head: tuple[int, bytes] | None = None
    problems: list[str] = field(default_factory=list)


class RetentionLog:
    def __init__(self, *, chain: KeyRing) -> None:
        self._chain = chain

    async def append(
        self,
        session: AsyncSession,
        *,
        kind: RetentionRecordKindEnum,
        counts: Mapping[str, int],
        conversation_id: str | None = None,
        user_id: str | None = None,
        deleted_at: datetime | None = None,
        actor: str | None = None,
    ) -> None:
        """
        In the caller's transaction, as its last step: it holds the chain's lock
        until the caller commits.
        """

        records = RetentionRecordRepository(session=session)
        await records.lock_chain()
        last = await records.last()
        record = RetentionRecord(
            sequence=last.sequence + 1 if last else 1,
            kind=kind.value,
            recorded_at=utcnow(),
            conversation_id=conversation_id,
            user_id=user_id,
            deleted_at=deleted_at,
            actor=actor,
            counts=dict(counts),
            chain_key_id=self._chain.active_id,
            previous_mac=last.mac if last else GENESIS,
        )
        record.mac = self._mac(record)
        session.add(record)
        await session.flush()

    async def verify(
        self, session: AsyncSession, *, expected_head: tuple[int, bytes] | None = None
    ) -> RetentionVerification:
        """Read only. A changed row is reported once, not every row after it."""

        result = RetentionVerification()
        previous, sequence, met = GENESIS, 0, expected_head is None
        async for record in RetentionRecordRepository(session=session).stream():
            if record.sequence != sequence + 1:
                result.problems.append(f"records {sequence + 1} to {record.sequence - 1}: missing")
            elif record.previous_mac != previous:
                result.problems.append(
                    f"record {record.sequence}: doesn't follow the one before it"
                )
            try:
                if not mac_matches(self._mac(record), record.mac):
                    result.problems.append(f"record {record.sequence}: changed")
            except UnknownKeyError:
                result.problems.append(
                    f"record {record.sequence}: its key {record.chain_key_id!r} is not loaded"
                )
            if expected_head is not None and record.sequence == expected_head[0]:
                met = mac_matches(expected_head[1], record.mac)
            previous, sequence = record.mac, record.sequence
            result.records += 1
        if expected_head is not None and not met:
            result.problems.append(
                f"record {expected_head[0]}: missing, or not the one with the given MAC"
            )
        result.head = (sequence, previous) if sequence else None
        return result

    def _mac(self, record: RetentionRecord) -> bytes:
        fields: dict[str, Value] = {
            "kind": record.kind,
            "recorded_at": record.recorded_at,
            "conversation_id": record.conversation_id,
            "user_id": record.user_id,
            "deleted_at": record.deleted_at,
            "actor": record.actor,
            "counts": json.dumps(record.counts, sort_keys=True, separators=(",", ":")),
        }
        return chain_mac(
            self._chain,
            key_id=record.chain_key_id,
            sequence=record.sequence,
            previous=record.previous_mac,
            fields=fields,
        )
