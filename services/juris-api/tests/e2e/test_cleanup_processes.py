"""
E2E: two real API processes and the cleanup of deleted chats' agent state, under
the lock and the confirmation that production uses (cleanup_process.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack
from pathlib import Path

import pytest
import pytest_asyncio

from adapters.persistence.sqlalchemy.models.cleanup_confirmation import CleanupConfirmation
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory
from application.services.agent_state_cleanup import BUSY_RETRY_S, CLEANUP_NAME
from tests.e2e.approving_client import ApprovingClient
from tests.e2e.conftest import register_and_login
from tests.e2e.deletion_helpers import (
    delete_conversation,
    has_state,
    new_conversation,
    runs_of,
)
from tests.e2e.hitl_helpers import start_pending_send
from tests.e2e.processes import free_port, python_process, wait_for_port

BACKEND = Path(__file__).resolve().parents[2]
# How often the second process finds the lock taken before it is let go.
REFUSALS = 2


@pytest_asyncio.fixture
async def confirmed() -> AsyncIterator[None]:
    """Production's confirmation, taken back unless the database had it already."""

    await dispose_engine()
    async with session_factory() as session:
        had_it = await session.get(CleanupConfirmation, CLEANUP_NAME) is not None
        if not had_it:
            session.add(CleanupConfirmation(name=CLEANUP_NAME, confirmed_by="test"))
            await session.commit()
    try:
        yield
    finally:
        if not had_it:
            async with session_factory() as session:
                await session.delete(await session.get(CleanupConfirmation, CLEANUP_NAME))
                await session.commit()
        await dispose_engine()


class Api:
    def __init__(self, folder: Path, name: str, ids: Path, hold: Path | None = None) -> None:
        self.port, self.log = free_port(), folder / f"{name}.log"
        self._cleanups = folder / f"{name}-cleanups.txt"
        self._cleanups.touch()
        self.env = {
            **os.environ,
            "PYTHONPATH": f"src{os.pathsep}.",
            "RAG_ENABLED": "false",
            "ENABLE_MESSAGING_TOOLS": "true",
            "DECISIONS": "send",
            "SEEN_FILE": str(folder / f"{name}-seen.txt"),
            "CLEANUP_IDS_FILE": str(ids),
            "CLEANUPS_FILE": str(self._cleanups),
            "HOLD_FILE": str(hold or ""),
        }
        self.client = ApprovingClient(base_url=f"http://127.0.0.1:{self.port}", timeout=60)

    def cleanups(self) -> list[tuple[float, dict[str, int] | None]]:
        """When each cleanup ended and what it did; None: the lock was taken."""

        return [tuple(json.loads(line)) for line in self._cleanups.read_text().splitlines()]


async def _until(check: Callable[[], bool], seconds: float = 15) -> None:
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_a_chat_deleted_while_another_process_cleans_loses_its_state_soon(
    tmp_path: Path, confirmed: None
) -> None:
    ids, hold = tmp_path / "ids.txt", tmp_path / "hold"
    ids.touch()
    hold.touch()
    cleaning, deleting = Api(tmp_path, "cleaning", ids, hold), Api(tmp_path, "deleting", ids)

    with ExitStack() as running:
        for api in (cleaning, deleting):
            process = running.enter_context(
                python_process(
                    ["-m", "tests.e2e.cleanup_process", str(api.port)],
                    cwd=BACKEND,
                    env=api.env,
                    log=api.log,
                )
            )
            await wait_for_port(api.port, process, api.log)
            # The one at startup is over, so the delete is what wakes it.
            await _until(lambda api=api: bool(api.cleanups()))

        async with cleaning.client, deleting.client:
            user = await register_and_login(cleaning.client)
            threads, chats = [], []
            for api in (cleaning, deleting):
                chat = await new_conversation(api.client, user)
                with ids.open("a") as listed:
                    listed.write(f"{chat}\n")
                await start_pending_send(api.client, user=user, conversation_id=chat)
                (run,) = await runs_of(chat)
                chats.append(chat)
                threads.append(run.thread_id)

            await delete_conversation(cleaning.client, chats[0], user)
            await _until(Path(f"{hold}.reached").exists)
            # That process looked for work and did it, but still has the lock.
            assert not await has_state(threads[0])
            before = len(deleting.cleanups())

            started = time.monotonic()
            await delete_conversation(deleting.client, chats[1], user)
            assert time.monotonic() - started < BUSY_RETRY_S / 2  # the user doesn't wait
            await _until(
                lambda: len(deleting.cleanups()) >= before + REFUSALS,
                REFUSALS * (BUSY_RETRY_S + 5),
            )
            refused = deleting.cleanups()[before:]
            assert [done for _, done in refused] == [None] * REFUSALS
            assert await has_state(threads[1])

            # Nothing wakes it again; its next turn by the clock is in 10 minutes.
            hold.unlink()
            await _until(lambda: deleting.cleanups()[-1][1] is not None)
            assert deleting.cleanups()[-1][1] == {"deleted": 1}
            assert not await has_state(threads[1])
