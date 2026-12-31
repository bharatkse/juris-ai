"""
Replaces the plain hashes that older versions wrote to the compliance log with
keyed ones (compliance_hash.py). Run by an operator only
(wiring/cli/compliance_hashes.py): the log is otherwise never changed, and the
plain hashes can't be brought back except from a backup.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.compliance_log import (
    ComplianceLogRepository,
    PlainHashRow,
)
from application.services.compliance_hash import KEY_ID_FIELD, ComplianceHasher
from application.services.retention_log import RetentionLog
from core.enums import RetentionRecordKindEnum


class ConversionRefusedError(Exception):
    """Nothing was changed. The message is for the operator."""


@dataclass(frozen=True, slots=True)
class ConversionPlan:
    rows: tuple[PlainHashRow, ...]

    @property
    def counts(self) -> Counter[str]:
        return Counter(row.event_type for row in self.rows)

    def missing_from(self, backup: Mapping[str, str]) -> list[str]:
        """
        IDs whose row, with its present hash, isn't in the backup: by row ID,
        the row as text.
        """

        return [
            row.id
            for row in self.rows
            if any(value not in backup.get(row.id, "") for value in row.hashes.values())
        ]


class ComplianceHashConversion:
    """
    ``admin_session_factory``: sessions of the table's owner, who alone can
    switch off the trigger that keeps the log unchanged. ``only_ids`` is for
    tests, which convert only rows they created.
    """

    def __init__(
        self,
        *,
        admin_session_factory: Callable[[], AsyncSession],
        hasher: ComplianceHasher,
        records: RetentionLog,
        only_ids: Collection[str] | None = None,
    ) -> None:
        self._session_factory = admin_session_factory
        self._hasher = hasher
        self._records = records
        self._only_ids = only_ids

    async def plan(self) -> ConversionPlan:
        """Read only."""

        async with self._session_factory() as session:
            return await self._plan(session)

    async def convert(
        self, *, shown: ConversionPlan, backup: Mapping[str, str], actor: str
    ) -> Counter[str]:
        """All of it in one transaction, or nothing. Counts per event type."""

        async with self._session_factory() as session:
            log = ComplianceLogRepository(session=session)
            # From here until the commit nobody else can write to the log. A
            # failure undoes this too: it is part of the transaction.
            await log.disable_immutability_guard()
            plan = await self._plan(session)
            if plan != shown:
                raise ConversionRefusedError("The rows to convert have changed. Look again.")
            if not plan.rows:
                raise ConversionRefusedError("There is nothing to convert.")
            if missing := plan.missing_from(backup):
                raise ConversionRefusedError(
                    f"The backup lacks {len(missing)} of the rows to convert."
                )
            for row in plan.rows:
                await log.replace_payload(row.id, self._converted(row))
            await log.enable_immutability_guard()
            await self._records.append(
                session,
                kind=RetentionRecordKindEnum.COMPLIANCE_HASHES_CONVERTED,
                counts=plan.counts,
                actor=actor,
            )
            await session.commit()
            return plan.counts

    async def _plan(self, session: AsyncSession) -> ConversionPlan:
        rows = await ComplianceLogRepository(session=session).list_plain_hashes(
            key_id_field=KEY_ID_FIELD, ids=self._only_ids
        )
        return ConversionPlan(rows=tuple(rows))

    def _converted(self, row: PlainHashRow) -> dict[str, Any]:
        payload = dict(row.payload)
        for name, sha256 in row.hashes.items():
            keyed = self._hasher.of_sha256(sha256, field=name)
            if not keyed:
                raise ConversionRefusedError("No compliance hash key is loaded.")
            payload.update(keyed)
        return payload
