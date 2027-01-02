"""
Lists calls and opens what they carried, for people who may (api/audit.py).

Opening a call and searching by recipient are recorded in the same chain,
with who, when and why. That record is saved first: if it can't be, nothing
is opened. Content past its period isn't opened either, erased or not yet.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from asyncpg import PostgresError  # type: ignore[import-untyped]
from juris_crypto import CryptoError
from sqlalchemy import ColumnElement, and_, case, exists, func, literal, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.keys import AuditKeys
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.audit.records import Event, Kind, read_id
from mcp_gateway.audit.sealing import open_content, recipient_hashes, seal_event
from mcp_gateway.audit.store import append
from mcp_gateway.audit.tables import audit_record_index, audit_record_keys, audit_records

logger = logging.getLogger(__name__)

# In place of an outcome: the call has none recorded.
UNFINISHED = "unfinished"


class ReadUnavailableError(Exception):
    """The audit can't be read, or the reading can't be recorded."""


@dataclass(frozen=True, slots=True)
class CallFilter:
    user_id: str | None = None
    server: str | None = None
    tool: str | None = None
    outcome: str | None = None
    since: datetime | None = None
    until: datetime | None = None


class AuditReader:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        keys: AuditKeys,
        retention: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._keys = keys
        self._retention = retention
        self._clock = clock

    async def calls(
        self, wanted: CallFilter, *, offset: int, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Newest first, without content; and how many there are."""

        first, last = _FIRST.c, _LAST.c
        conditions = [
            column == value
            for column, value in (
                (first.user_id, wanted.user_id),
                (first.server, wanted.server),
                (first.tool, wanted.tool),
            )
            if value is not None
        ]
        if wanted.outcome is not None:
            conditions.append(
                last.id.is_(None)
                if wanted.outcome == UNFINISHED
                else last.outcome == wanted.outcome
            )
        if wanted.since is not None:
            conditions.append(first.received_at >= wanted.since)
        if wanted.until is not None:
            conditions.append(first.received_at < wanted.until)
        return await self._list(conditions, offset=offset, limit=limit)

    async def calls_to(
        self, recipient: str, *, reader: Caller, reason: str, offset: int, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Calls with this recipient whose content is still kept."""

        await self._record(
            f"{uuid.uuid4().hex}.{Kind.SEARCH}",
            Kind.SEARCH,
            reader,
            {"reason": reason, "recipient": recipient},
        )
        digests = [
            found.digest for found in recipient_hashes(recipient, index_keys=self._keys.index)
        ]
        found = exists().where(
            audit_record_index.c.record_id == _FIRST.c.id,
            audit_record_index.c.digest.in_(digests),
        )
        return await self._list(
            [found, _FIRST.c.received_at >= self._cutoff()], offset=offset, limit=limit
        )

    async def open(self, call_id: str, *, reader: Caller, reason: str) -> dict[str, Any] | None:
        """One call with what it carried. None if there is no such call."""

        items, _ = await self._list([_FIRST.c.call_id == call_id], offset=0, limit=1)
        if not items:
            return None
        await self._record(
            read_id(call_id, uuid.uuid4().hex), Kind.READ, reader, {"reason": reason}
        )

        columns = audit_records.c
        rows = await self._fetch(
            select(audit_records, audit_record_keys.c.key_id, audit_record_keys.c.wrapped_key)
            .join(audit_record_keys, audit_record_keys.c.record_id == columns.id)
            .where(columns.call_id == call_id, columns.received_at >= self._cutoff())
        )
        request = result = None
        for row in rows:
            try:
                content = open_content(row, self._keys.content)
            except CryptoError as exc:
                logger.error(
                    "audit_record_unreadable",
                    extra={"fields": {"record_id": row["id"], "error_type": type(exc).__name__}},
                )
                raise ReadUnavailableError from None
            if row["kind"] == Kind.FINISHED:
                result = content
            else:
                request = content
        prefix = read_id(call_id, "")
        readings = await self._fetch(
            select(columns.user_id, columns.occurred_at)
            .where(columns.kind == Kind.READ.value, columns.id.startswith(prefix, autoescape=True))
            .order_by(columns.sequence)
        )
        return {
            **items[0],
            "request": request,
            "result": result,
            "opened": [{"user_id": row["user_id"], "at": row["occurred_at"]} for row in readings],
        }

    async def _list(
        self, conditions: list[ColumnElement[bool]], *, offset: int, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        first, last = _FIRST.c, _LAST.c
        joined = _FIRST.outerjoin(
            _LAST, and_(last.call_id == first.call_id, last.kind.in_(_LAST_KINDS))
        )
        # A refused request is one record, its first and its last.
        chosen = [first.kind.in_(_FIRST_KINDS), *conditions]
        kept = and_(
            first.received_at >= self._cutoff(),
            exists().where(audit_record_keys.c.record_id.in_([first.id, last.id])),
        )
        had = or_(
            first.ciphertext.is_not(None),
            last.ciphertext.is_not(None),
            first.content_dropped,
            func.coalesce(last.content_dropped, literal(False)),
        )
        total = await self._fetch(
            select(func.count().label("n")).select_from(joined).where(*chosen)
        )
        rows = await self._fetch(
            select(
                first.call_id,
                first.received_at,
                last.occurred_at.label("finished_at"),
                first.user_id,
                first.role,
                first.agent,
                first.server,
                first.tool,
                func.coalesce(last.outcome, UNFINISHED).label("outcome"),
                last.reason,
                last.rule,
                last.latency_ms,
                case((kept, "kept"), (had, "erased"), else_="none").label("content"),
            )
            .select_from(joined)
            .where(*chosen)
            .order_by(first.received_at.desc(), first.sequence.desc())
            .offset(offset)
            .limit(limit)
        )
        return [dict(row) for row in rows], total[0]["n"]

    async def _record(self, id_: str, kind: Kind, reader: Caller, content: dict[str, Any]) -> None:
        now = self._clock()
        record = seal_event(
            Event(
                id=id_,
                kind=kind,
                # Its own, so that it isn't erased with the call it is about.
                call_id=uuid.uuid4().hex,
                occurred_at=now,
                received_at=now,
                user_id=reader.user_id,
                role=reader.role,
                token_id=reader.token_id,
            ),
            content,
            content_keys=self._keys.content,
            index_keys=self._keys.index,
        )
        try:
            async with self._engine.begin() as connection:
                await append(connection, record, chain=self._keys.chain, retention=self._retention)
        except _DATABASE_ERRORS as exc:
            raise self._unavailable(exc) from None

    async def _fetch(self, query: Any) -> list[Mapping[Any, Any]]:
        try:
            async with self._engine.connect() as connection:
                return list((await connection.execute(query)).mappings())
        except _DATABASE_ERRORS as exc:
            raise self._unavailable(exc) from None

    @staticmethod
    def _unavailable(exc: Exception) -> ReadUnavailableError:
        logger.error("audit_read_unavailable", extra={"fields": {"error_type": type(exc).__name__}})
        return ReadUnavailableError()

    def _cutoff(self) -> datetime:
        return self._clock() - self._retention


_DATABASE_ERRORS = (SQLAlchemyError, PostgresError, OSError, TimeoutError)
_FIRST = audit_records.alias("first")
_LAST = audit_records.alias("last")
_FIRST_KINDS = [Kind.RECEIVED.value, Kind.REFUSED.value]
_LAST_KINDS = [Kind.FINISHED.value, Kind.REFUSED.value]
