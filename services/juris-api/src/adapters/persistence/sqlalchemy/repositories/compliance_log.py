"""
Compliance log repository.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.compliance_log import ComplianceLog
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository

if TYPE_CHECKING:
    from core.enums import ComplianceEventTypeEnum


# The payload fields that hold a hash of what a user or an agent wrote.
_HASH_FIELDS = ("message_hash", "content_hash")

_PLAIN_HASHES = """
select id, event_type::text as event_type, payload from compliance_log
where json_extract_path_text(payload::json, cast(:key_id_field as text)) is null
  and coalesce(json_extract_path_text(payload::json, 'message_hash'),
               json_extract_path_text(payload::json, 'content_hash')) ~ '^[0-9a-f]{64}$'
  and (cast(:ids as varchar[]) is null or id = any(cast(:ids as varchar[])))
order by id
"""


@dataclass(frozen=True, slots=True)
class PlainHashRow:
    """A row whose hash has no key, from before hashes were keyed."""

    id: str
    event_type: str
    payload: dict[str, Any]

    @property
    def hashes(self) -> dict[str, str]:
        return {name: self.payload[name] for name in _HASH_FIELDS if name in self.payload}


class ComplianceLogRepository(BaseRepository[ComplianceLog]):
    """
    Persistence for the compliance log.

    Insert-only for normal operation -- no update() exists, and the
    one deliberate exception to "no delete either" is
    delete_older_than(), which exists solely to back the explicit,
    opt-in retention purge (ComplianceLogService.purge_older_than()).
    See ComplianceLog's docstring on immutability for why this table
    doesn't otherwise allow deletes. This repository does not decide
    what belongs in a row (payload shape, the no-raw-content rule) or
    whether/when a purge should run -- that is ComplianceLogService's
    job; this class only persists, queries, and (on explicit request)
    deletes.

    A real DB-level BEFORE UPDATE OR DELETE trigger (migration
    48e4b24358b7_add_compliance_log_immutability_.py) additionally
    blocks UPDATE/DELETE unconditionally -- including for this table's
    owner/superuser role, which the earlier REVOKE-based migration
    (9338dbb3a96f) cannot restrict (see its docstring). delete_older_than()
    above will therefore fail against a real database unless the
    trigger has first been disabled via disable_immutability_guard()
    below -- see scripts/python/purge_compliance_log.py, and
    ComplianceHashConversion for replace_payload(), the only two
    callers that do this.
    """

    _model = ComplianceLog

    # Must match the trigger name the migration creates
    # (48e4b24358b7_add_compliance_log_immutability_.py) -- kept here,
    # next to the only methods that reference it, rather than in the
    # migration itself, since a migration's identifiers are meant to
    # be a one-time historical record, not imported by application
    # code.
    _IMMUTABILITY_TRIGGER = "compliance_log_immutable_guard_trigger"

    def __init__(
        self,
        *,
        session: AsyncSession,
    ) -> None:
        super().__init__(session=session)

    async def create(
        self,
        entity: ComplianceLog,
    ) -> ComplianceLog:
        """
        Persist a compliance log entry.
        """

        return await self.persist(entity)

    async def list_for_user(
        self,
        *,
        user_id: str,
        start: datetime,
        end: datetime,
        event_type: ComplianceEventTypeEnum | None = None,
        limit: int = 500,
    ) -> list[ComplianceLog]:
        """
        The core discovery query: "everything the system knew and
        decided for user X between date A and B" -- a single scan on
        ix_compliance_log_user_created, chronological order, no joins.
        Follow-up detail (retrieved chunk text, approval reasoning,
        full response content) resolves separately through the
        identifiers each row's payload carries -- see
        ComplianceLogService's module docstring.
        """

        statement = (
            self.select()
            .where(
                self._model.user_id == user_id,
                self._model.created_at >= start,
                self._model.created_at <= end,
            )
            .order_by(
                self._model.created_at.asc(),
            )
            .limit(limit)
        )

        if event_type is not None:
            statement = statement.where(self._model.event_type == event_type)

        result = await self._session.execute(statement)

        return list(result.scalars().all())

    async def count_older_than(
        self,
        *,
        cutoff: datetime,
    ) -> int:
        """
        Read-only count of rows delete_older_than(cutoff) would
        remove -- backs a dry-run report (scripts/python/
        purge_compliance_log.py without --yes) so an operator can see
        the impact before ever calling the destructive method.
        """

        statement = (
            select(func.count())
            .select_from(self._model)
            .where(
                self._model.created_at < cutoff,
            )
        )

        result = await self._session.execute(statement)

        return int(result.scalar_one())

    async def delete_older_than(
        self,
        *,
        cutoff: datetime,
    ) -> int:
        """
        Permanently delete every row with created_at < cutoff.

        Bulk DELETE, not a load-then-delete-each loop -- rows can
        number in the millions once real retention data accumulates.
        No caller in this codebase invokes this except
        ComplianceLogService.purge_older_than(), which is itself never
        called automatically -- see that method's docstring for the
        explicit-opt-in guard that makes exposing this safe.

        synchronize_session=False: this is a pure bulk operation, not
        one that needs the ORM to keep any already-loaded in-session
        objects consistent with rows it just deleted (the caller isn't
        expected to keep using stale ComplianceLog instances after a
        purge) -- the default "evaluate" strategy instead tries to
        re-evaluate the WHERE clause in Python against every object
        already in the session's identity map, which breaks here with
        a naive-vs-aware datetime comparison the instant any row's
        created_at has round-tripped through the DB driver.
        """

        statement = (
            delete(self._model)
            .where(self._model.created_at < cutoff)
            .execution_options(synchronize_session=False)
        )

        result = await self._session.execute(statement)

        # AsyncSession.execute()'s declared return type is the generic
        # Result[Any]; a DELETE actually returns a CursorResult, which
        # does carry .rowcount at runtime -- mypy can't see that from
        # the generic signature alone.
        return result.rowcount or 0  # type: ignore[attr-defined]

    async def disable_immutability_guard(self, *, lock_timeout_seconds: float = 5.0) -> None:
        """
        Disable the DB-level immutability trigger so the caller's
        NEXT statement on this connection (expected to be
        delete_older_than()) can actually succeed.

        ALTER TABLE ... DISABLE TRIGGER is catalog-level, not
        connection/session-scoped: every connection against this
        database sees the trigger as disabled until
        enable_immutability_guard() runs, not just this one. Callers
        must re-enable it as soon as possible (a try/finally, not a
        best-effort cleanup) -- see scripts/python/
        purge_compliance_log.py, the only caller.

        The ALTER needs an ACCESS EXCLUSIVE lock. A chat turn holds a
        lock on compliance_log until it commits, and while the ALTER
        waits for it, every other compliance_log insert queues behind
        the ALTER -- including the same turn's own insert from another
        session, so the turn never commits: a wait Postgres can't see
        as a deadlock. On 2026-12-07 that held a chat turn for 45
        minutes. With lock_timeout_seconds (transaction-local) the ALTER
        gives up instead (asyncpg LockNotAvailableError, "lock
        timeout"); run the purge again when traffic is quiet.
        """

        await self._session.execute(
            text(f"SET LOCAL lock_timeout = '{round(lock_timeout_seconds * 1000)}ms'"),
        )
        await self._session.execute(
            text(f"ALTER TABLE compliance_log DISABLE TRIGGER {self._IMMUTABILITY_TRIGGER}"),
        )

    async def enable_immutability_guard(self) -> None:
        """
        Re-enable the trigger disable_immutability_guard() turned off.
        """

        await self._session.execute(
            text(f"ALTER TABLE compliance_log ENABLE TRIGGER {self._IMMUTABILITY_TRIGGER}"),
        )

    async def list_plain_hashes(
        self, *, key_id_field: str, ids: Collection[str] | None = None
    ) -> list[PlainHashRow]:
        """Rows with a plain sha256; with ids, only among those."""

        rows = await self._session.execute(
            text(_PLAIN_HASHES),
            {"key_id_field": key_id_field, "ids": None if ids is None else list(ids)},
        )
        return [PlainHashRow(row.id, row.event_type, row.payload) for row in rows]

    async def replace_payload(self, row_id: str, payload: dict[str, Any]) -> None:
        """
        Only for the conversion of old hashes, with the guard disabled.
        updated_at stays: the event didn't change.
        """

        await self._session.execute(
            update(self._model)
            .where(self._model.id == row_id)
            .values(payload=payload, updated_at=self._model.updated_at)
            .execution_options(synchronize_session=False)
        )

    async def list_for_request(
        self,
        *,
        request_id: object,
    ) -> list[ComplianceLog]:
        """
        Full reconstruction of one request/turn -- every row sharing
        its request_id, in chronological order. Single index
        (ix_compliance_log_request_id).
        """

        statement = (
            self.select()
            .where(self._model.request_id == request_id)
            .order_by(self._model.created_at.asc())
        )

        result = await self._session.execute(statement)

        return list(result.scalars().all())
