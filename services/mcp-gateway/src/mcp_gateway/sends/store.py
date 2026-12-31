"""
Claims approvals in Postgres, for all gateway processes.

A claim is committed before the write is sent. It is released only if the
write provably was not; after a crash it stays, and the approval is used up.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.errors import ApprovalUnavailableError, ApprovalUsedError
from mcp_gateway.sends.tables import OPEN, RELEASED, USED, approval_uses

logger = logging.getLogger(__name__)

# Longer than the API lets an approved message be retried: 24 hours, and at
# most 7 days (HITL_SEND_WINDOW_HOURS).
KEPT_FOR = timedelta(days=8)


class ApprovalStore:
    def __init__(self, *, engine: AsyncEngine, timeout_s: float) -> None:
        self._engine = engine
        self._timeout_s = timeout_s
        self._tasks: set[asyncio.Task[bool]] = set()

    async def claim(self, *, approval_id: str, token_id: str, call_id: str) -> None:
        """
        Raises ApprovalUsedError if this token or another one for the same
        approval has claimed it, and ApprovalUnavailableError if that can't be
        read or saved. Goes on if the caller leaves: the claim then stays.
        """

        try:
            claimed = await self._in_background(
                self._insert(approval_id=approval_id, token_id=token_id, call_id=call_id)
            )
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

    async def close(self) -> None:
        while self._tasks:
            await asyncio.wait(self._tasks)

    async def _insert(self, *, approval_id: str, token_id: str, call_id: str) -> bool:
        async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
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
                .where(approval_uses.c.token_id == token_id, approval_uses.c.state == OPEN)
                .values(state=state, finished_at=func.now())
            )
            return True

    async def _in_background(self, work: Coroutine[Any, Any, bool]) -> bool:
        """In a task of its own: a caller that leaves cancels only the wait."""

        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(task)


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
