"""
Shows and changes the send switches, for the admin routes and the operator's
command. With the operator's role: the call path can only read them.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from asyncpg import PostgresError  # type: ignore[import-untyped]
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.audit.keys import AuditKeys
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.audit.records import Event, Kind
from mcp_gateway.audit.sealing import seal_event
from mcp_gateway.audit.store import append
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.registry.models import ToolAccess
from mcp_gateway.sends.store import SWITCH_LOCK
from mcp_gateway.sends.tables import CONFIRMING, OPEN, approval_uses, send_switches

logger = logging.getLogger(__name__)

BLOCKED = "blocked"
ALLOWED = "allowed"


class SwitchesUnavailableError(Exception):
    """The switches can't be read, or a change can't be saved and recorded."""


class UnknownScopeError(Exception):
    """No such server, or it has no such tool that sends."""


@dataclass(frozen=True, slots=True)
class Switch:
    # None for every server, or every tool of the server.
    server: str | None
    tool: str | None
    blocked: bool
    # None: never changed. Then only the one for everything is off.
    changed_at: datetime | None = None
    changed_by: str | None = None


@dataclass(frozen=True, slots=True)
class SwitchState:
    # MCP_GATEWAY_BLOCK_WRITES: nothing is sent, whatever the switches say.
    blocked_by_setting: bool
    # The one for everything first, then each server and its tools.
    switches: tuple[Switch, ...]
    # Sends that passed the switches and may not have ended yet. They finish.
    running: int


class SwitchStore:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        registry: ServerRegistry,
        keys: AuditKeys,
        retention: timedelta,
        block_writes: bool,
        # How long a send can take at most: an older one without an end was cut
        # short.
        longest_send: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._keys = keys
        self._retention = retention
        self._block_writes = block_writes
        self._longest_send = longest_send
        self._clock = clock
        self._scopes: list[tuple[str, str]] = [("", "")]
        for server in registry.servers():
            tools = [tool.name for tool in server.tools if tool.access is not ToolAccess.READ]
            if tools:
                self._scopes += [(server.name, ""), *((server.name, name) for name in tools)]

    async def state(self) -> SwitchState:
        try:
            async with self._engine.connect() as connection:
                return await self._read(connection)
        except _DATABASE_ERRORS as exc:
            raise _unavailable(exc) from None

    async def change(
        self, *, server: str | None, tool: str | None, blocked: bool, by: Caller, reason: str
    ) -> SwitchState:
        """
        Saved and recorded in the audit together, or not at all. The answer
        counts every send that got past the switch before.
        """

        scope = (server or "", tool or "")
        if scope not in self._scopes:
            raise UnknownScopeError
        now = self._clock()
        change_id = uuid.uuid4().hex
        record = seal_event(
            Event(
                id=f"{change_id}.{Kind.SWITCH}",
                kind=Kind.SWITCH,
                call_id=change_id,
                occurred_at=now,
                received_at=now,
                user_id=by.user_id,
                role=by.role,
                token_id=by.token_id,
                server=server,
                tool=tool,
                outcome=BLOCKED if blocked else ALLOWED,
            ),
            {"reason": reason},
            content_keys=self._keys.content,
            index_keys=self._keys.index,
        )
        values = {"blocked": blocked, "changed_at": now, "changed_by": by.user_id}
        try:
            async with self._engine.begin() as connection:
                await connection.execute(select(func.pg_advisory_xact_lock(SWITCH_LOCK)))
                await connection.execute(
                    insert(send_switches)
                    .values(server=scope[0], tool=scope[1], **values)
                    .on_conflict_do_update(index_elements=["server", "tool"], set_=values)
                )
                state = await self._read(connection)
                await append(connection, record, chain=self._keys.chain, retention=self._retention)
        except _DATABASE_ERRORS as exc:
            raise _unavailable(exc) from None
        logger.warning(
            "send_switch_changed",
            extra={
                "fields": {
                    "server": server,
                    "tool": tool,
                    "blocked": blocked,
                    "user_id": by.user_id,
                    "running": state.running,
                }
            },
        )
        return state

    async def _read(self, connection: AsyncConnection) -> SwitchState:
        rows = {
            (row.server, row.tool): row for row in await connection.execute(select(send_switches))
        }
        running = await connection.scalar(
            select(func.count())
            .select_from(approval_uses)
            .where(
                approval_uses.c.state.in_((OPEN, CONFIRMING)),
                func.coalesce(approval_uses.c.confirmed_at, approval_uses.c.claimed_at)
                > func.now() - self._longest_send,
            )
        )
        switches = []
        for server, tool in self._scopes:
            row = rows.get((server, tool))
            switches.append(
                Switch(
                    server=server or None,
                    tool=tool or None,
                    blocked=row.blocked if row is not None else not server,
                    changed_at=row.changed_at if row is not None else None,
                    changed_by=row.changed_by if row is not None else None,
                )
            )
        return SwitchState(
            blocked_by_setting=self._block_writes, switches=tuple(switches), running=running or 0
        )


def _unavailable(exc: Exception) -> SwitchesUnavailableError:
    logger.error("send_switches_unavailable", extra={"fields": {"error_type": type(exc).__name__}})
    return SwitchesUnavailableError()


_DATABASE_ERRORS = (SQLAlchemyError, PostgresError, OSError, TimeoutError)
