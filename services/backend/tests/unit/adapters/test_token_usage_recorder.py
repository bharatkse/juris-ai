"""
TokenUsageRecorder over the unit SQLite database: call rows and quota
counters are written, only counted calls reach the counters, the shutdown
flush writes what is queued, and every failure drops with a metric instead
of raising.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import String, Text, inspect, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import adapters.persistence.token_usage_recorder as recorder_module
from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.models.user_token_quota_usage import UserTokenQuotaUsage
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    QuotaCounterKey,
    UserTokenQuotaUsageRepository,
)
from adapters.persistence.token_usage_recorder import TokenUsageRecorder, quota_increments
from core.token_usage import LLMCallTokenUsageDTO

KOLKATA = ZoneInfo("Asia/Kolkata")
# Sunday 23:59 and Monday 00:01 in Kolkata.
SUNDAY_NIGHT = datetime(2026, 1, 4, 18, 29, tzinfo=UTC)
MONDAY_MORNING = datetime(2026, 1, 4, 18, 31, tzinfo=UTC)


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, expire_on_commit=False)


def _call(
    *,
    user_id: str | None,
    request_id: str,
    provider: str = "groq",
    total: int | None = 100,
    created_at: datetime = MONDAY_MORNING,
    status: str = "ok",
    reasoning: int | None = None,
) -> LLMCallTokenUsageDTO:
    return LLMCallTokenUsageDTO(
        user_id=user_id,
        conversation_id="conv_1",
        request_id=request_id,
        role="query",
        provider=provider,
        model=f"{provider}-model",
        status=status,  # type: ignore[arg-type]
        latency_ms=12,
        created_at=created_at,
        input_tokens=None if total is None else total - 10,
        output_tokens=None if total is None else 10,
        reasoning_tokens=reasoning,
        total_tokens=total,
    )


def _ids() -> tuple[str, str]:
    return f"user_{uuid.uuid4().hex}", f"req-{uuid.uuid4().hex}"


async def _rows(sessions: async_sessionmaker[AsyncSession], request_id: str):
    async with sessions() as session:
        result = await session.scalars(
            select(LLMCallTokenUsage).where(LLMCallTokenUsage.request_id == request_id)
        )
        return list(result.all())


async def _counters(sessions: async_sessionmaker[AsyncSession], user_id: str):
    async with sessions() as session:
        result = await session.execute(
            select(
                UserTokenQuotaUsage.quota_window,
                UserTokenQuotaUsage.window_start,
                UserTokenQuotaUsage.tokens_used,
            ).where(UserTokenQuotaUsage.user_id == user_id)
        )
        return sorted(result.all())


def test_only_remote_calls_made_for_a_user_are_counted() -> None:
    user_id, request_id = "user_1", "req-1"
    calls = [
        _call(user_id=user_id, request_id=request_id, provider="groq", total=100),
        _call(user_id=user_id, request_id=request_id, provider="xai", total=50),
        _call(user_id=user_id, request_id=request_id, provider="local", total=900),
        _call(user_id=None, request_id=request_id, provider="groq", total=900),
        _call(user_id=user_id, request_id=request_id, provider="groq", total=None, status="error"),
    ]

    increments = quota_increments(calls, KOLKATA)

    assert increments == {
        QuotaCounterKey(user_id=user_id, window="daily", window_start=date(2026, 1, 5)): 150,
        QuotaCounterKey(user_id=user_id, window="weekly", window_start=date(2026, 1, 5)): 150,
    }


def test_calls_either_side_of_kolkata_midnight_go_to_their_own_windows() -> None:
    calls = [
        _call(user_id="user_1", request_id="r", created_at=SUNDAY_NIGHT, total=10),
        _call(user_id="user_1", request_id="r", created_at=MONDAY_MORNING, total=20),
    ]

    increments = quota_increments(calls, KOLKATA)

    assert increments[QuotaCounterKey("user_1", "daily", date(2026, 1, 4))] == 10
    assert increments[QuotaCounterKey("user_1", "daily", date(2026, 1, 5))] == 20
    assert increments[QuotaCounterKey("user_1", "weekly", date(2025, 12, 29))] == 10
    assert increments[QuotaCounterKey("user_1", "weekly", date(2026, 1, 5))] == 20


@pytest.mark.asyncio
async def test_the_shutdown_flush_writes_every_queued_call(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id, request_id = _ids()
    # A batch window far longer than the test: only stop() can write them.
    recorder = TokenUsageRecorder(session_factory=sessions, timezone=KOLKATA, flush_seconds=60)
    recorder.start()
    for provider in ("groq", "xai", "local"):
        recorder.record(_call(user_id=user_id, request_id=request_id, provider=provider))
    recorder.record(_call(user_id=None, request_id=request_id))

    await recorder.stop()

    rows = await _rows(sessions, request_id)
    assert sorted(row.provider for row in rows) == ["groq", "groq", "local", "xai"]
    assert sum(row.total_tokens or 0 for row in rows) == 400
    # groq + xai for the user; the local call and the user-less call aren't counted.
    assert await _counters(sessions, user_id) == [
        ("daily", date(2026, 1, 5), 200),
        ("weekly", date(2026, 1, 5), 200),
    ]


@pytest.mark.asyncio
async def test_stop_writes_calls_queued_after_the_loop_ended(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id, request_id = _ids()
    recorder = TokenUsageRecorder(
        session_factory=sessions, timezone=KOLKATA, batch_size=2, flush_seconds=60
    )
    for _ in range(5):
        recorder.record(_call(user_id=user_id, request_id=request_id))

    await recorder.stop()

    assert len(await _rows(sessions, request_id)) == 5


@pytest.mark.asyncio
async def test_failed_and_reasoning_calls_are_stored_as_reported(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id, request_id = _ids()
    recorder = TokenUsageRecorder(session_factory=sessions, timezone=KOLKATA)
    recorder.record(_call(user_id=user_id, request_id=request_id, provider="xai", reasoning=40))
    recorder.record(_call(user_id=user_id, request_id=request_id, total=None, status="error"))

    await recorder.stop()

    rows = {row.status: row for row in await _rows(sessions, request_id)}
    assert rows["ok"].reasoning_tokens == 40
    assert (rows["error"].input_tokens, rows["error"].total_tokens) == (None, None)


@pytest.mark.asyncio
async def test_a_failed_counter_write_keeps_the_call_rows(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id, request_id = _ids()
    recorder = TokenUsageRecorder(session_factory=sessions, timezone=KOLKATA)
    recorder.record(_call(user_id=user_id, request_id=request_id))

    with (
        patch.object(
            UserTokenQuotaUsageRepository,
            "add_tokens",
            AsyncMock(side_effect=RuntimeError("counter table locked")),
        ),
        patch.object(recorder_module.metrics, "record_token_quota_error") as errors,
    ):
        await recorder.stop()

    assert len(await _rows(sessions, request_id)) == 1
    assert await _counters(sessions, user_id) == []
    errors.assert_called_once_with(operation="write")


@pytest.mark.asyncio
async def test_a_failed_row_write_drops_the_batch_with_the_metric() -> None:
    broken = MagicMock(side_effect=RuntimeError("db down"))
    recorder = TokenUsageRecorder(session_factory=broken, timezone=KOLKATA)
    recorder.record(_call(user_id=None, request_id="r"))
    recorder.record(_call(user_id=None, request_id="r"))

    with patch.object(recorder_module.metrics, "record_llm_call_token_usage_dropped") as dropped:
        await recorder.stop()

    dropped.assert_called_once_with(reason="write_failed", count=2)


def test_a_full_queue_drops_the_call_with_the_metric() -> None:
    recorder = TokenUsageRecorder(session_factory=MagicMock(), timezone=KOLKATA, max_queue=1)
    recorder.record(_call(user_id=None, request_id="r"))

    with patch.object(recorder_module.metrics, "record_llm_call_token_usage_dropped") as dropped:
        recorder.record(_call(user_id=None, request_id="r"))

    dropped.assert_called_once_with(reason="queue_full", count=1)


@pytest.mark.parametrize("model", [LLMCallTokenUsage, UserTokenQuotaUsage])
def test_no_usage_table_has_a_column_that_could_hold_text(model: type) -> None:
    for column in inspect(model).columns:
        assert not isinstance(column.type, Text), column.name
        if isinstance(column.type, String):
            assert (column.type.length or 0) <= 128, column.name
