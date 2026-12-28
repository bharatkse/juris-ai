"""
The token usage repositories over the unit SQLite database: per-query sums
over the call rows, counter upserts, the admin per-user listing, the
per-minute request counter and the retention prune.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_request_rate_counter import (
    UserRequestRateCounterRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    QuotaCounterKey,
    UserTokenQuotaUsageRepository,
)
from core.token_usage import LLMCallTokenUsageDTO

DAY = datetime(2026, 1, 7, tzinfo=UTC)


def _uid() -> str:
    return f"user_{uuid.uuid4().hex}"


def _call(
    user_id: str,
    request_id: str,
    *,
    provider: str = "groq",
    model: str = "m-1",
    total: int | None = 100,
    at: datetime = DAY,
) -> LLMCallTokenUsageDTO:
    return LLMCallTokenUsageDTO(
        user_id=user_id,
        conversation_id="conv_1",
        request_id=request_id,
        role="query",
        provider=provider,
        model=model,
        status="ok" if total is not None else "error",
        latency_ms=5,
        created_at=at,
        total_tokens=total,
    )


@pytest.mark.asyncio
async def test_a_query_s_usage_is_the_sum_of_its_calls(db_session: AsyncSession) -> None:
    user_id = _uid()
    repository = LLMCallTokenUsageRepository(session=db_session)
    calls = [
        _call(user_id, "req-a", provider="local", model="qwen", total=300, at=DAY),
        _call(
            user_id,
            "req-a",
            provider="groq",
            model="llama",
            total=200,
            at=DAY + timedelta(seconds=1),
        ),
        _call(
            user_id, "req-a", provider="xai", model="grok", total=50, at=DAY + timedelta(seconds=2)
        ),
        _call(
            user_id,
            "req-a",
            provider="groq",
            model="llama",
            total=None,
            at=DAY + timedelta(seconds=3),
        ),
        _call(user_id, "req-b", total=10, at=DAY + timedelta(hours=1)),
    ]
    await repository.add_many(calls)

    queries, count = await repository.queries_between(
        user_id=user_id, start=DAY, end=DAY + timedelta(days=1), limit=50
    )

    assert count == 2
    # Newest first.
    assert [query.request_id for query in queries] == ["req-b", "req-a"]
    query = queries[1]
    assert query.total_tokens == sum(call.total_tokens or 0 for call in calls[:4]) == 550
    assert query.quota_tokens == 250
    assert query.by_model == {"qwen": 300, "llama": 200, "grok": 50}
    assert query.created_at.replace(tzinfo=UTC) == DAY

    rows, total = await repository.calls_for_request(request_id="req-a", offset=0, limit=20)
    assert total == 4
    assert [row.model for row in rows] == ["qwen", "llama", "grok", "llama"]
    assert sum(row.total_tokens or 0 for row in rows) == query.total_tokens


@pytest.mark.asyncio
async def test_a_query_belongs_to_the_day_its_first_call_was_made(db_session: AsyncSession) -> None:
    user_id = _uid()
    repository = LLMCallTokenUsageRepository(session=db_session)
    late = DAY - timedelta(seconds=1)
    await repository.add_many(
        [
            _call(user_id, "req-late", at=late),
            _call(user_id, "req-late", at=DAY + timedelta(seconds=1)),
        ]
    )

    queries, count = await repository.queries_between(
        user_id=user_id, start=DAY, end=DAY + timedelta(days=1), limit=50
    )

    assert (queries, count) == ([], 0)


@pytest.mark.asyncio
async def test_the_query_list_is_capped_but_the_count_is_not(db_session: AsyncSession) -> None:
    user_id = _uid()
    repository = LLMCallTokenUsageRepository(session=db_session)
    await repository.add_many(
        [_call(user_id, f"req-{i}", at=DAY + timedelta(minutes=i)) for i in range(5)]
    )

    queries, count = await repository.queries_between(
        user_id=user_id, start=DAY, end=DAY + timedelta(days=1), limit=2
    )

    assert count == 5
    assert [query.request_id for query in queries] == ["req-4", "req-3"]


@pytest.mark.asyncio
async def test_counters_add_up_across_upserts(db_session: AsyncSession) -> None:
    user_id = _uid()
    repository = UserTokenQuotaUsageRepository(session=db_session)
    day = QuotaCounterKey(user_id=user_id, window="daily", window_start=date(2026, 1, 7))
    week = QuotaCounterKey(user_id=user_id, window="weekly", window_start=date(2026, 1, 5))

    await repository.add_tokens({day: 100, week: 100}, now=DAY)
    await repository.add_tokens({day: 25, week: 25}, now=DAY)
    await repository.add_tokens({day: 0}, now=DAY)

    used = await repository.used(
        user_id=user_id, starts={"daily": date(2026, 1, 7), "weekly": date(2026, 1, 5)}
    )
    assert used == {"daily": 125, "weekly": 125}
    assert await repository.used(user_id=user_id, starts={"daily": date(2026, 1, 8)}) == {
        "daily": 0
    }


@pytest.mark.asyncio
async def test_users_in_a_window_are_listed_most_used_first(db_session: AsyncSession) -> None:
    repository = UserTokenQuotaUsageRepository(session=db_session)
    # A window no other test writes to.
    start = date(2031, 3, 3)
    light, heavy = _uid(), _uid()
    await repository.add_tokens(
        {
            QuotaCounterKey(light, "weekly", start): 10,
            QuotaCounterKey(heavy, "weekly", start): 900,
            QuotaCounterKey(heavy, "daily", start): 900,
        },
        now=DAY,
    )

    rows, total = await repository.users_in_window(
        window="weekly", window_start=start, offset=0, limit=20
    )

    assert total == 2
    assert rows == [(heavy, 900), (light, 10)]


@pytest.mark.asyncio
async def test_each_request_in_a_minute_counts(db_session: AsyncSession) -> None:
    user_id = _uid()
    repository = UserRequestRateCounterRepository(session=db_session)
    minute = datetime(2026, 1, 7, 10, 15, tzinfo=UTC)

    counts = [await repository.increment(user_id=user_id, window_start=minute) for _ in range(3)]
    next_minute = await repository.increment(
        user_id=user_id, window_start=minute + timedelta(minutes=1)
    )

    assert counts == [1, 2, 3]
    assert next_minute == 1


@pytest.mark.asyncio
async def test_the_prune_removes_only_rows_past_the_cutoff(db_session: AsyncSession) -> None:
    user_id = _uid()
    calls = LLMCallTokenUsageRepository(session=db_session)
    counters = UserTokenQuotaUsageRepository(session=db_session)
    # Far in the past, so no other test's rows are older.
    old = datetime(2001, 1, 1, tzinfo=UTC)
    await calls.add_many([_call(user_id, "req-old", at=old), _call(user_id, "req-new", at=DAY)])
    await counters.add_tokens(
        {
            QuotaCounterKey(user_id, "daily", old.date()): 5,
            QuotaCounterKey(user_id, "daily", DAY.date()): 5,
        },
        now=DAY,
    )
    cutoff = datetime(2001, 1, 2, tzinfo=UTC)

    assert await calls.count_before(cutoff) == 1
    assert await calls.delete_before(cutoff) == 1
    assert await counters.count_before(cutoff.date()) == 1
    assert await counters.delete_before(cutoff.date()) == 1

    remaining, _ = await calls.calls_for_request(request_id="req-new", offset=0, limit=20)
    assert len(remaining) == 1
    assert await calls.count_before(cutoff) == 0
