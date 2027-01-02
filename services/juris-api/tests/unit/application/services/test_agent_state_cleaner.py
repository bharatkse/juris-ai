"""
When AgentStateCleaner runs the cleanup and the purge. What is deleted:
tests/e2e/test_agent_state_cleanup.py and test_conversation_purge.py.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from adapters.observability.metrics import metrics
from application.services.agent_state_cleanup import (
    BUSY_RETRY_S,
    CLEANUP_INTERVAL_S,
    AgentStateCleaner,
)
from application.services.conversation_purge import PurgePlan


@pytest.fixture
def cleanup() -> MagicMock:
    return MagicMock(
        confirm_new_database=AsyncMock(),
        is_confirmed=AsyncMock(return_value=True),
        run=AsyncMock(return_value=Counter()),
    )


@pytest.fixture
def purge() -> MagicMock:
    on = PurgePlan(days=30, confirmed_days=30, state_cleanup_on=True)
    return MagicMock(
        confirm_new_database=AsyncMock(), status=AsyncMock(return_value=on), run=AsyncMock()
    )


@pytest_asyncio.fixture
async def cleaner(cleanup: MagicMock, purge: MagicMock) -> AsyncIterator[AgentStateCleaner]:
    cleaner = AgentStateCleaner(cleanup=cleanup, purge=purge)
    yield cleaner
    await cleaner.stop()


@pytest.mark.asyncio
async def test_it_runs_at_startup_and_when_woken(
    cleaner: AgentStateCleaner, cleanup: MagicMock, purge: MagicMock
) -> None:
    assert CLEANUP_INTERVAL_S == 600

    await cleaner.start()
    cleanup.confirm_new_database.assert_awaited_once_with()
    await asyncio.sleep(0.01)
    assert cleanup.run.await_count == 1

    cleaner.wake()
    await asyncio.sleep(0.01)
    assert cleanup.run.await_count == 2
    # The purge keeps to its interval.
    assert purge.run.await_count == 1


@pytest.mark.asyncio
async def test_it_runs_every_interval_and_survives_a_failure(
    cleanup: MagicMock, purge: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    cleanup.confirm_new_database.side_effect = ConnectionError("down")
    cleanup.run.side_effect = [
        ConnectionError("down"),
        Counter(),
        Counter(),
        asyncio.CancelledError,
    ]
    purge.run.side_effect = [ConnectionError("down"), None, None]
    cleaner = AgentStateCleaner(cleanup=cleanup, purge=purge, interval_s=0.01)

    await cleaner.start()
    await asyncio.sleep(0.2)
    await cleaner.stop()

    assert cleanup.run.await_count == 4
    assert "Agent state cleanup failed; it is tried again later." in caplog.text
    # Neither one's failure stops the other.
    assert purge.run.await_count == 3
    assert "Purging conversations failed; it is tried again later." in caplog.text


@pytest.mark.asyncio
async def test_it_tries_again_soon_while_another_process_is_at_it(
    cleanup: MagicMock, purge: MagicMock
) -> None:
    assert BUSY_RETRY_S == 5

    cleanup.run.side_effect = [None, None, Counter(), AssertionError("too early")]
    cleaner = AgentStateCleaner(cleanup=cleanup, purge=purge, busy_retry_s=0.01)
    await cleaner.start()
    await asyncio.sleep(0.2)
    await cleaner.stop()

    # Until it had its turn; with nothing to do, it waits for the whole interval.
    assert cleanup.run.await_count == 3
    # The purge keeps to its interval.
    assert purge.run.await_count == 1


@pytest.mark.asyncio
async def test_a_retry_that_fails_is_counted_and_left_to_the_scheduled_turn(
    cleanup: MagicMock, purge: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    cleanup.run.side_effect = [None, ConnectionError("down"), Counter(deleted=1), Counter()]
    cleaner = AgentStateCleaner(cleanup=cleanup, purge=purge, interval_s=0.2, busy_retry_s=0.01)

    with patch.object(metrics, "record_agent_state_cleanup") as counted:
        await cleaner.start()
        await asyncio.sleep(0.1)
        assert cleanup.run.await_count == 2
        counted.assert_called_once_with(result="failed")
        assert "Agent state cleanup failed; it is tried again later." in caplog.text

        await asyncio.sleep(0.2)
        await cleaner.stop()
    assert cleanup.run.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("days", "confirmed_days", "has_keys", "warning"),
    [
        (30, None, True, "not confirmed yet"),
        (7, 30, True, "the period is shorter than the one confirmed"),
        (30, 30, True, None),
        (30, 30, False, "a retention key is missing"),
        (None, 30, False, None),
    ],
)
async def test_startup_says_when_nothing_is_purged(
    cleaner: AgentStateCleaner,
    purge: MagicMock,
    caplog: pytest.LogCaptureFixture,
    days: int | None,
    confirmed_days: int | None,
    has_keys: bool,
    warning: str | None,
) -> None:
    purge.status.return_value = PurgePlan(
        days=days, confirmed_days=confirmed_days, state_cleanup_on=True, has_keys=has_keys
    )

    await cleaner.start()

    messages = [r.getMessage() for r in caplog.records if "are not purged" in r.getMessage()]
    assert len(messages) == (warning is not None)
    if warning:
        assert warning in messages[0]
