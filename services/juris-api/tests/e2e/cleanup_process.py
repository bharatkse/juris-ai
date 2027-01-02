"""
The real API as a process of its own, for test_cleanup_processes.py: as in
api_process.py, with its own background cleanup of deleted chats' agent state,
under the real lock and confirmation. Two things differ: it sees only the chats
listed in CLEANUP_IDS_FILE, so nothing else in the test database is deleted, and
with HOLD_FILE set, a cleanup that has done its work keeps the lock until that
file is gone. Each cleanup's result is a line in CLEANUPS_FILE.

    python -m tests.e2e.cleanup_process <port>
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

from application.services.agent_state_cleanup import AgentStateCleanup, CleanupPlan
from tests.e2e import api_process
from wiring.factories.agent_state import create_agent_state_cleanup

_run, _clean = AgentStateCleanup.run, AgentStateCleanup._run


class _ListedChats:
    """Read each time: the test adds its chats as it creates them."""

    def __iter__(self) -> Iterator[str]:
        return iter(Path(os.environ["CLEANUP_IDS_FILE"]).read_text().split())


def _limited_cleanup() -> AgentStateCleanup:
    cleanup = create_agent_state_cleanup()
    cleanup._conversation_ids = _ListedChats()  # type: ignore[assignment]
    return cleanup


async def _noted_run(self: AgentStateCleanup) -> Counter[str] | None:
    done = await _run(self)
    with Path(os.environ["CLEANUPS_FILE"]).open("a") as cleanups:
        cleanups.write(json.dumps([time.time(), done]) + "\n")
    return done


async def _clean_and_hold(self: AgentStateCleanup, plan: CleanupPlan) -> Counter[str]:
    done = await _clean(self, plan)
    hold = os.environ.get("HOLD_FILE")
    if done and hold:
        Path(f"{hold}.reached").touch()
        while Path(hold).exists():
            await asyncio.sleep(0.05)
    return done


def main() -> None:
    with (
        patch("main.create_agent_state_cleanup", _limited_cleanup),
        patch.object(AgentStateCleanup, "run", _noted_run),
        patch.object(AgentStateCleanup, "_run", _clean_and_hold),
    ):
        api_process.main()


if __name__ == "__main__":
    main()
