"""
Postgres session-level advisory locks: one runner at a time across every
API worker and CLI process (pg_try_advisory_lock; a worker that doesn't get
the lock skips, it never waits).

The lock lives on one dedicated connection held for as long as the caller
holds the lock (a pooled session would hand its connection back on commit,
lock and all), outside any transaction, so nothing sits idle in
transaction. The connection closing releases the lock, so a worker that
dies mid-run frees it. Not Postgres (SQLite in unit tests): always held.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

# The first key of every two-key advisory lock taken here; the second is
# hashtext(name). Keeps these apart from any other advisory lock user.
LOCK_NAMESPACE = 7_201_220


class AdvisoryLock:
    def __init__(self, *, engine: AsyncEngine, prefix: str) -> None:
        self._engine = engine
        self._prefix = prefix

    @asynccontextmanager
    async def hold(self, name: str) -> AsyncIterator[bool]:
        """Try the lock ``prefix:name``: yields whether this caller has it."""

        if self._engine.dialect.name != "postgresql":
            yield True
            return
        key = {"namespace": LOCK_NAMESPACE, "name": f"{self._prefix}:{name}"}
        async with self._engine.connect() as connection:
            held = bool(
                (
                    await connection.execute(
                        text("SELECT pg_try_advisory_lock(:namespace, hashtext(:name))"), key
                    )
                ).scalar_one()
            )
            await connection.commit()
            try:
                yield held
            finally:
                if held:
                    await connection.execute(
                        text("SELECT pg_advisory_unlock(:namespace, hashtext(:name))"), key
                    )
                    await connection.commit()
