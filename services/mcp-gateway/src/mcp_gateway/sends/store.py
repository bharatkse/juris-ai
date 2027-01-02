"""
Checks the send switches and claims approvals in Postgres, for all gateway processes.

A claim is committed before the write is sent. It is released only if the
write provably was not; after a crash it stays, and the approval is used up.

The switches are read in the claim's transaction, under a lock that changing
one waits for: once a change is saved, no claim made before it is still
unseen, and none after it goes against it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.errors import (
    ApprovalUnavailableError,
    ApprovalUsedError,
    GatewayError,
    SendsBlockedError,
)
from mcp_gateway.sends.tables import (
    CONFIRMING,
    OPEN,
    RELEASED,
    USED,
    WAITING,
    approval_uses,
    send_switches,
)

logger = logging.getLogger(__name__)

# Longer than the API lets an approved message be retried: 24 hours, and at
# most 7 days (HITL_SEND_WINDOW_HOURS).
KEPT_FOR = timedelta(days=8)

# Of pg_advisory_xact_lock: "mcpgwswi", any constant no one else uses. Claims
# share it; a change of a switch takes it alone.
SWITCH_LOCK = 0x6D63706777737769


# More to check or save in the claim's transaction. A GatewayError undoes it.
Step = Callable[[AsyncConnection], Awaitable[None]]


class ApprovalStore:
    def __init__(
        self, *, engine: AsyncEngine, timeout_s: float, block_writes: bool = False
    ) -> None:
        self._engine = engine
        self._block_writes = block_writes
        self._timeout_s = timeout_s
        self._tasks: set[asyncio.Task[bool]] = set()

    async def claim(
        self,
        *,
        server: str,
        tool: str,
        approval_id: str,
        token_id: str,
        call_id: str,
        also: Step | None = None,
    ) -> None:
        """
        Raises SendsBlockedError while sends are switched off, ApprovalUsedError
        if this token or another one for the same approval has claimed it, and
        ApprovalUnavailableError if either can't be read or saved. Goes on if
        the caller leaves: the claim then stays.
        """

        if self._block_writes:
            raise SendsBlockedError
        try:
            claimed = await self._in_background(
                self._insert(
                    server=server,
                    tool=tool,
                    approval_id=approval_id,
                    token_id=token_id,
                    call_id=call_id,
                    also=also,
                )
            )
        except GatewayError:
            raise
        except Exception as exc:
            _warn("The approval could not be claimed.", exc)
            raise ApprovalUnavailableError from None
        if not claimed:
            raise ApprovalUsedError

    async def finish(self, *, token_id: str, sent: bool) -> None:
        """
        ``sent`` False only if it is certain. Never raises: a claim that
        can't be updated stays open, which allows nothing.
        """

        try:
            await self._in_background(self._set_state(token_id, USED if sent else RELEASED))
        except Exception as exc:
            _warn("The use of an approval could not be updated.", exc)

    async def outcome(self, approval_id: str) -> str | None:
        """
        What is certain about an approval's use, as the state of its claim; the
        last one that wasn't released, if any. None: never claimed.
        """

        try:
            async with asyncio.timeout(self._timeout_s), self._engine.connect() as connection:
                states: Sequence[str] = (
                    await connection.scalars(
                        select(approval_uses.c.state).where(
                            approval_uses.c.approval_id == approval_id
                        )
                    )
                ).all()
        except Exception as exc:
            _warn("The use of an approval could not be read.", exc)
            raise ApprovalUnavailableError from None
        return next((state for state in states if state != RELEASED), RELEASED if states else None)

    async def decline(self, *, token_id: str, also: Step) -> None:
        """The user said no to the vendor's question: nothing was or will be sent."""

        await self._move(
            token_id, {"state": RELEASED, "finished_at": func.now()}, before=WAITING, also=also
        )

    async def close(self) -> None:
        while self._tasks:
            await asyncio.wait(self._tasks)

    async def wait(self, *, token_id: str, also: Step) -> None:
        """
        The claim waits for the user's answer; nothing was sent. Raises
        ApprovalUnavailableError if that can't be saved.
        """

        await self._move(token_id, {"state": WAITING}, before=OPEN, also=also)

    async def confirm(self, *, server: str, tool: str, token_id: str, also: Step) -> None:
        """
        The user allowed it: one confirming call may be made, once. Raises
        what claim() raises; then the claim goes on waiting.
        """

        if self._block_writes:
            raise SendsBlockedError

        async def checked(connection: AsyncConnection) -> None:
            await connection.execute(select(func.pg_advisory_xact_lock_shared(SWITCH_LOCK)))
            if await _blocked(connection, server=server, tool=tool):
                raise SendsBlockedError
            await also(connection)

        await self._move(
            token_id,
            {"state": CONFIRMING, "confirmed_at": func.now()},
            before=WAITING,
            also=checked,
        )

    async def _move(
        self, token_id: str, values: dict[str, Any], *, before: str, also: Step
    ) -> None:
        async def move() -> bool:
            async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
                await also(connection)
                moved = await connection.scalar(
                    update(approval_uses)
                    .where(approval_uses.c.token_id == token_id, approval_uses.c.state == before)
                    .values(**values)
                    .returning(approval_uses.c.token_id)
                )
                if moved is None:
                    raise ApprovalUsedError
                return True

        try:
            await self._in_background(move())
        except GatewayError:
            raise
        except Exception as exc:
            _warn("The use of an approval could not be updated.", exc)
            raise ApprovalUnavailableError from None

    async def _insert(
        self,
        *,
        server: str,
        tool: str,
        approval_id: str,
        token_id: str,
        call_id: str,
        also: Step | None,
    ) -> bool:
        async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
            await connection.execute(select(func.pg_advisory_xact_lock_shared(SWITCH_LOCK)))
            if await _blocked(connection, server=server, tool=tool):
                raise SendsBlockedError
            if also is not None:
                await also(connection)
            inserted = await connection.scalar(
                insert(approval_uses)
                .values(
                    token_id=token_id,
                    approval_id=approval_id,
                    call_id=call_id,
                    state=OPEN,
                    claimed_at=func.now(),
                )
                # Either key. Waits for another process that is claiming it.
                .on_conflict_do_nothing()
                .returning(approval_uses.c.token_id)
            )
            return inserted is not None

    async def _set_state(self, token_id: str, state: str) -> bool:
        async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
            await connection.execute(
                update(approval_uses)
                .where(
                    approval_uses.c.token_id == token_id,
                    approval_uses.c.state.in_((OPEN, CONFIRMING)),
                )
                .values(state=state, finished_at=func.now())
            )
            return True

    async def _in_background(self, work: Coroutine[Any, Any, bool]) -> bool:
        """In a task of its own: a caller that leaves cancels only the wait."""

        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(task)


async def _blocked(connection: AsyncConnection, *, server: str, tool: str) -> bool:
    switches = send_switches.c
    rows = await connection.execute(
        select(switches.server, switches.blocked).where(
            switches.server.in_(["", server]), switches.tool.in_(["", tool])
        )
    )
    found = [(row.server, row.blocked) for row in rows]
    return any(blocked for _, blocked in found) or not any(name == "" for name, _ in found)


async def delete_old_uses(engine: AsyncEngine) -> int:
    """With the operator's role. No token or retry can still use these approvals."""

    async with engine.begin() as connection:
        result = await connection.execute(
            delete(approval_uses).where(approval_uses.c.claimed_at < func.now() - KEPT_FOR)
        )
        return result.rowcount


async def keep_uses_short(engine: AsyncEngine, *, interval_s: float) -> None:
    """For as long as the gateway runs."""

    while True:
        try:
            await delete_old_uses(engine)
        except Exception as exc:
            _warn("Old uses of approvals could not be deleted.", exc)
        await asyncio.sleep(interval_s)


def _warn(text: str, exc: Exception) -> None:
    logger.warning(text, extra={"fields": {"error_type": type(exc).__name__}})
