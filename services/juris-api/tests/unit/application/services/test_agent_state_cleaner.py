"""When AgentStateCleaner runs the cleanup. What is deleted: tests/e2e/test_agent_state_cleanup.py."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from application.services.agent_state_cleanup import CLEANUP_INTERVAL_S, AgentStateCleaner


@pytest.fixture
def cleanup() -> MagicMock:
    return MagicMock(
        confirm_new_database=AsyncMock(), is_confirmed=AsyncMock(return_value=True), run=AsyncMock()
    )


@pytest_asyncio.fixture
async def cleaner(cleanup: MagicMock) -> AsyncIterator[AgentStateCleaner]:
    cleaner = AgentStateCleaner(cleanup=cleanup)
    yield cleaner
    await cleaner.stop()


@pytest.mark.asyncio
async def test_it_runs_at_startup_and_when_woken(
    cleaner: AgentStateCleaner, cleanup: MagicMock
) -> None:
    assert CLEANUP_INTERVAL_S == 600

    await cleaner.start()
    cleanup.confirm_new_database.assert_awaited_once_with()
    await asyncio.sleep(0.01)
    assert cleanup.run.await_count == 1

    cleaner.wake()
    await asyncio.sleep(0.01)
    assert cleanup.run.await_count == 2


@pytest.mark.asyncio
async def test_it_runs_every_interval_and_survives_a_failure(
    cleanup: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    cleanup.confirm_new_database.side_effect = ConnectionError("down")
    cleanup.run.side_effect = [ConnectionError("down"), None, None, asyncio.CancelledError]
    cleaner = AgentStateCleaner(cleanup=cleanup, interval_s=0.01)

    await cleaner.start()
    await asyncio.sleep(0.2)
    await cleaner.stop()

    assert cleanup.run.await_count == 4
    assert "Agent state cleanup failed; it is tried again later." in caplog.text
