"""
Records calls: to the database, or to the outbox while that is away.

What happens when a record can't be saved in the database:

- A new write is refused, and so never sent.
- A new read goes on, recorded in the outbox. It is refused only if the outbox
  has no room either.
- The outcome of a call goes to the outbox. If that fails too, the caller
  still gets the true result, and no write is accepted until the outcome has
  been saved. It is kept in memory for that; if this process ends first, the
  call stays unfinished in the audit and the verify command reports it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, TypeVar

from mcp.types import CallToolResult

from mcp_gateway.audit.keys import AuditKeys
from mcp_gateway.audit.outbox import Outbox, UnreadableEntryError
from mcp_gateway.audit.records import Event, Kind, Record
from mcp_gateway.audit.sealing import seal_event
from mcp_gateway.audit.store import AuditStore, Head, StoreUnavailableError
from mcp_gateway.errors import AuditUnavailableError, ContentTooLargeError

logger = logging.getLogger(__name__)

T = TypeVar("T")


class State(StrEnum):
    """What ``/health`` says about the audit."""

    OK = "ok"
    # Records wait in the outbox: the database is away, or was a moment ago.
    DEGRADED = "degraded"
    # An outcome could not be saved anywhere yet. Writes are refused.
    FAILING = "failing"


@dataclass(frozen=True, slots=True)
class Caller:
    user_id: str
    role: str | None = None
    agent: str | None = None
    token_id: str | None = None


@dataclass(slots=True)
class Call:
    """A call being recorded, between ``received()`` and ``finished()``."""

    caller: Caller
    server: str | None
    tool: str | None
    write: bool
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    received_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # Its outcome matters: it may have been sent.
    accepted: bool = False
    # Its first record is in the outbox, so the second goes there too.
    in_outbox: bool = False


class Recorder:
    def __init__(
        self,
        *,
        store: AuditStore,
        outbox: Outbox,
        keys: AuditKeys,
        save_timeout_s: float,
        max_content_bytes: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._outbox = outbox
        self._keys = keys
        self._save_timeout_s = save_timeout_s
        self._max_content_bytes = max_content_bytes
        self._clock = clock
        # Outcomes saved nowhere yet.
        self._unsaved: list[Record] = []
        # The disk has files to replay, as far as this process knows.
        self._outbox_used = True
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def state(self) -> State:
        if self._unsaved:
            return State.FAILING
        return State.DEGRADED if self._outbox_used else State.OK

    async def received(
        self,
        call: Call,
        *,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        recipients: tuple[str, ...] = (),
    ) -> None:
        """
        Record a call before anything is decided about it. ``server`` and
        ``tool`` are as the caller wrote them. Raises AuditUnavailableError
        or ContentTooLargeError: the call must not go on.
        """

        content: dict[str, Any] = {"server": server, "tool": tool, "arguments": arguments}
        too_large = _size(content) > self._max_content_bytes
        if too_large:
            content = {"too_large": True}
        record = self._seal(
            Event(
                id=f"{call.id}.received",
                kind=Kind.RECEIVED,
                call_id=call.id,
                occurred_at=call.received_at,
                received_at=call.received_at,
                user_id=call.caller.user_id,
                role=call.caller.role,
                agent=call.caller.agent,
                token_id=call.caller.token_id,
                server=call.server,
                tool=call.tool,
            ),
            content,
            recipients={name: arguments.get(name) for name in recipients if not too_large},
        )

        if not await self._in_background(self._save_received(call, record)):
            raise AuditUnavailableError
        if too_large:
            raise ContentTooLargeError
        call.accepted = True

    async def finished(
        self,
        call: Call,
        *,
        outcome: str,
        reason: str,
        rule: str | None,
        latency_ms: int,
        result: CallToolResult | None,
    ) -> Head | None:
        """
        Record what became of a call. Never raises for a storage problem, and
        goes on if the caller is gone. ``result`` only for a write: what a
        read returned isn't kept.
        """

        now = self._clock()
        record = self._seal(
            Event(
                id=f"{call.id}.finished",
                kind=Kind.FINISHED,
                call_id=call.id,
                occurred_at=now,
                received_at=call.received_at,
                user_id=call.caller.user_id,
                role=call.caller.role,
                agent=call.caller.agent,
                token_id=call.caller.token_id,
                server=call.server,
                tool=call.tool,
                outcome=outcome,
                reason=reason,
                rule=rule,
                latency_ms=latency_ms,
            ),
            self._result_content(result),
        )
        return await self._in_background(self._save_outcome(call, record))

    def refused(
        self, caller: Caller, *, server: str | None, typed_server: str, reason: str
    ) -> None:
        """A signed-in caller's request that never became a call. Doesn't wait."""

        now = self._clock()
        call_id = uuid.uuid4().hex
        record = self._seal(
            Event(
                id=f"{call_id}.refused",
                kind=Kind.REFUSED,
                call_id=call_id,
                occurred_at=now,
                received_at=now,
                user_id=caller.user_id,
                role=caller.role,
                agent=caller.agent,
                token_id=caller.token_id,
                server=server,
                outcome="not_sent",
                reason=reason,
            ),
            None if server is not None else {"server": typed_server[: self._max_content_bytes]},
        )
        self._start(self._save_refusal(record))

    async def run(self, *, interval_s: float) -> None:
        """Empties the outbox, for as long as the gateway runs."""

        while True:
            try:
                await self.catch_up()
            except Exception:
                logger.exception("Replaying the audit outbox failed.")
            await asyncio.sleep(interval_s)

    async def catch_up(self) -> None:
        """Save what is waiting: outcomes in memory first, then the outbox."""

        while self._unsaved:
            record = self._unsaved[0]
            try:
                await self._store.save(record)
            except StoreUnavailableError:
                if not await self._to_outbox(record, is_outcome=True):
                    return
            self._unsaved.pop(0)
            if not self._unsaved:
                logger.info("audit_outcomes_saved")

        with self._outbox.replaying() as mine:
            if mine:
                await self._replay()
            else:
                self._outbox_used = bool(await asyncio.to_thread(self._outbox.entries))

    async def close(self) -> None:
        """Wait for records being saved; each has its own time limit."""

        while self._tasks:
            await asyncio.wait(self._tasks)
        if self._unsaved:
            with suppress(Exception):
                await self.catch_up()
        if self._unsaved:
            logger.error("audit_outcomes_lost", extra={"fields": {"count": len(self._unsaved)}})
        await self._store.close()

    # ------------------------------------------------------------------

    async def _save_received(self, call: Call, record: Record) -> bool:
        """Whether the call may go on."""

        if not (call.write and self._unsaved):
            try:
                await self._store.save(record)
                return True
            except StoreUnavailableError:
                pass
        # A write that is refused is still recorded, if the outbox can.
        call.in_outbox = await self._to_outbox(record, is_outcome=False)
        return call.in_outbox and not call.write

    async def _save_outcome(self, call: Call, record: Record) -> Head | None:
        if not call.in_outbox:
            try:
                return await self._store.save(record)
            except StoreUnavailableError:
                pass
        if not await self._to_outbox(record, is_outcome=True) and call.accepted:
            self._unsaved.append(record)
            # The alert: a call was made and its outcome is only in memory.
            logger.error(
                "audit_outcome_not_saved",
                extra={"fields": {"call_id": call.id, "write": call.write}},
            )
        return None

    async def _save_refusal(self, record: Record) -> None:
        try:
            await self._store.save(record)
        except StoreUnavailableError:
            if not await self._to_outbox(record, is_outcome=False):
                logger.error("audit_refusal_not_saved")

    async def _to_outbox(self, record: Record, *, is_outcome: bool) -> bool:
        started = time.monotonic()
        try:
            # A disk that hangs must not hold up the call.
            async with asyncio.timeout(self._save_timeout_s):
                await asyncio.to_thread(self._outbox.add, record, is_outcome=is_outcome)
        except Exception as exc:  # OutboxFullError, TimeoutError, or a mistake of ours
            logger.error(
                "audit_outbox_unavailable",
                extra={
                    "fields": {
                        "error_type": type(exc).__name__,
                        "waited_ms": round((time.monotonic() - started) * 1000),
                    }
                },
            )
            return False
        self._outbox_used = True
        return True

    async def _replay(self) -> None:
        entries = await asyncio.to_thread(self._outbox.entries)
        saved = unreadable = 0
        for entry in entries:
            try:
                record = await asyncio.to_thread(self._outbox.read, entry)
            except FileNotFoundError:
                continue
            except UnreadableEntryError as exc:
                # Kept: its key may be missing. The others don't wait for it.
                unreadable += 1
                logger.error(
                    "audit_outbox_entry_unreadable",
                    extra={"fields": {"file": entry.path.name, "error_type": str(exc)}},
                )
                continue
            try:
                await self._store.save(record)
            except StoreUnavailableError:
                return
            await asyncio.to_thread(self._outbox.remove, entry)
            saved += 1
        if saved:
            logger.info("audit_outbox_replayed", extra={"fields": {"records": saved}})
        self._outbox_used = unreadable > 0

    def _seal(
        self,
        event: Event,
        content: dict[str, Any] | None,
        *,
        recipients: dict[str, Any] | None = None,
    ) -> Record:
        return seal_event(
            event,
            content,
            content_keys=self._keys.content,
            index_keys=self._keys.index,
            recipients=recipients,
        )

    def _result_content(self, result: CallToolResult | None) -> dict[str, Any] | None:
        if result is None:
            return None
        content = {"result": result.model_dump(mode="json", by_alias=True, exclude_none=True)}
        size = _size(content)
        # The call was made, whatever it answered: its outcome is recorded.
        return {"too_large": True, "bytes": size} if size > self._max_content_bytes else content

    async def _in_background(self, work: Coroutine[Any, Any, T]) -> T:
        """In a task of its own: a caller that leaves cancels only the wait."""

        return await asyncio.shield(self._start(work))

    def _start(self, work: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _size(content: dict[str, Any]) -> int:
    return len(json.dumps(content, ensure_ascii=False).encode())
