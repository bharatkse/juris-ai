"""AgentRunTracker: what it does around a run. On Postgres: tests/e2e/test_conversation_deletion.py."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from application.services.agent_runs import AgentRunTracker
from core.exceptions.httpx import ConversationDeletedError

RUN = {"thread_id": "t-1", "conversation_id": "conv-1", "user_id": "user-1", "limit_s": 10.0}


@pytest.fixture
def runs() -> Iterator[MagicMock]:
    with (
        patch("application.services.agent_runs.AgentRunRepository") as repository,
        patch("application.services.agent_runs.ConversationRepository") as conversations,
    ):
        repository.return_value.start = AsyncMock(return_value=True)
        repository.return_value.end = AsyncMock()
        conversations.return_value.lock_active = AsyncMock(return_value=True)
        repository.return_value.lock_active = conversations.return_value.lock_active
        yield repository.return_value


@pytest.fixture
def tracker(runs: MagicMock) -> AgentRunTracker:
    tracker = AgentRunTracker(session_factory=lambda: AsyncMock())
    tracker.on_stopped = MagicMock()
    return tracker


@pytest.mark.asyncio
async def test_a_run_is_recorded_before_it_starts_and_when_it_ends(
    tracker: AgentRunTracker, runs: MagicMock
) -> None:
    async with tracker.track(**RUN):
        runs.start.assert_awaited_once()
        runs.end.assert_not_awaited()

    runs.end.assert_awaited_once()
    tracker.on_stopped.assert_not_called()  # type: ignore[attr-defined]
    assert tracker.cancel("conv-1") == 0


@pytest.mark.asyncio
async def test_cancel_stops_every_run_of_that_conversation_only(
    tracker: AgentRunTracker, runs: MagicMock
) -> None:
    async def run(thread: str, conversation: str) -> None:
        async with tracker.track(**RUN | {"thread_id": thread, "conversation_id": conversation}):
            await asyncio.sleep(0.2)

    tasks = [asyncio.create_task(run(*r)) for r in (("a", "c1"), ("b", "c1"), ("c", "c2"))]
    await asyncio.sleep(0.05)

    assert tracker.cancel("c1") == 2
    assert tracker.cancel("c1") == 0  # asked already

    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert [type(result) for result in results] == [
        ConversationDeletedError,
        ConversationDeletedError,
        type(None),
    ]
    assert runs.end.await_count == 3
    assert tracker.on_stopped.call_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_a_runs_own_timeout_is_not_a_deleted_conversation(tracker: AgentRunTracker) -> None:
    with pytest.raises(TimeoutError):
        async with tracker.track(**RUN):
            raise TimeoutError


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", ["lock_active", "start"])
async def test_nothing_runs_for_a_deleted_conversation(
    tracker: AgentRunTracker, runs: MagicMock, refusal: str
) -> None:
    getattr(runs, refusal).return_value = False

    with pytest.raises(ConversationDeletedError):
        async with tracker.track(**RUN):
            pytest.fail("it ran")
    runs.end.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_run_succeeds_although_its_end_cannot_be_recorded(
    tracker: AgentRunTracker, runs: MagicMock
) -> None:
    runs.end.side_effect = ConnectionError("down")

    async with tracker.track(**RUN):
        pass


@pytest.mark.asyncio
async def test_the_end_is_recorded_although_the_request_keeps_being_cancelled(
    tracker: AgentRunTracker, runs: MagicMock
) -> None:
    recorded = asyncio.Event()

    async def slow_end(**_kwargs: object) -> None:
        await asyncio.sleep(0.05)
        recorded.set()

    runs.end.side_effect = slow_end

    async def run() -> None:
        async with tracker.track(**RUN):
            await asyncio.sleep(10)

    task = asyncio.create_task(run())
    await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    await asyncio.wait_for(recorded.wait(), 1)
