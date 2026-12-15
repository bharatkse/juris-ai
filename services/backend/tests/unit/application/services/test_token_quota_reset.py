"""
TokenQuotaResetService: a manual reset zeroes only the chosen current
windows in user_token_quota_usage, audits each with its actor, and never
touches llm_call_token_usage; over the unit SQLite database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_token_quota_reset import UserTokenQuotaReset
from adapters.persistence.sqlalchemy.models.user_token_quota_usage import UserTokenQuotaUsage
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    QuotaCounterKey,
    UserTokenQuotaUsageRepository,
)
from application.services.token_quota_reset import QuotaWindowReset, TokenQuotaResetService
from config.settings import get_settings
from core.exceptions.httpx import UserNotFoundError
from core.quota import QuotaWindow

# Wednesday 2026-01-07 12:00 in Kolkata: the day started 2026-01-07, the week 2026-01-05.
NOW = datetime(2026, 1, 7, 6, 30, tzinfo=UTC)
TODAY = date(2026, 1, 7)
THIS_WEEK = date(2026, 1, 5)
YESTERDAY = date(2026, 1, 6)


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _kolkata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings().rate_limit, "USAGE_QUOTA_TIMEZONE", "Asia/Kolkata")


async def _user(sessions: async_sessionmaker[AsyncSession]) -> str:
    async with sessions() as session:
        user = User(email=f"reset-{uuid.uuid4().hex}@example.com", password_hash="x")
        session.add(user)
        await session.commit()
        return user.id


async def _spend(sessions: async_sessionmaker[AsyncSession], user_id: str) -> None:
    async with sessions() as session:
        await UserTokenQuotaUsageRepository(session=session).add_tokens(
            {
                QuotaCounterKey(user_id=user_id, window="daily", window_start=YESTERDAY): 50,
                QuotaCounterKey(user_id=user_id, window="daily", window_start=TODAY): 700,
                QuotaCounterKey(user_id=user_id, window="weekly", window_start=THIS_WEEK): 900,
            },
            now=NOW,
        )
        session.add(
            LLMCallTokenUsage(
                user_id=user_id,
                request_id=f"req-{uuid.uuid4().hex}",
                role="query",
                provider="groq",
                model="m",
                total_tokens=700,
                status="ok",
                latency_ms=10,
                created_at=NOW,
            )
        )
        await session.commit()


async def _counters(
    sessions: async_sessionmaker[AsyncSession], user_id: str
) -> dict[tuple[str, date], int]:
    async with sessions() as session:
        rows = await session.execute(
            select(
                UserTokenQuotaUsage.quota_window,
                UserTokenQuotaUsage.window_start,
                UserTokenQuotaUsage.tokens_used,
            ).where(UserTokenQuotaUsage.user_id == user_id)
        )
        return {(window, start): tokens for window, start, tokens in rows.all()}


async def _reset(
    sessions: async_sessionmaker[AsyncSession],
    user_id: str,
    windows: tuple[QuotaWindow, ...],
    *,
    actor_id: str,
) -> list[QuotaWindowReset]:
    async with sessions() as session:
        return await TokenQuotaResetService(session=session, clock=lambda: NOW).reset(
            user_id=user_id, windows=windows, actor_id=actor_id, request_id="req-reset"
        )


@pytest.mark.asyncio
async def test_a_daily_reset_zeroes_only_todays_counter_and_keeps_the_history(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id, actor_id = await _user(sessions), await _user(sessions)
    await _spend(sessions, user_id)

    resets = await _reset(sessions, user_id, ("daily",), actor_id=actor_id)

    assert resets == [QuotaWindowReset(window="daily", window_start=TODAY, tokens_cleared=700)]
    assert await _counters(sessions, user_id) == {
        ("daily", YESTERDAY): 50,
        ("daily", TODAY): 0,
        ("weekly", THIS_WEEK): 900,
    }
    async with sessions() as session:
        calls = await session.scalar(
            select(func.count())
            .select_from(LLMCallTokenUsage)
            .where(LLMCallTokenUsage.user_id == user_id)
        )
        audit = (
            await session.scalars(
                select(UserTokenQuotaReset).where(UserTokenQuotaReset.user_id == user_id)
            )
        ).all()
    assert calls == 1
    assert [
        (row.quota_window, row.window_start, row.tokens_cleared, row.reset_by, row.request_id)
        for row in audit
    ] == [("daily", TODAY, 700, actor_id, "req-reset")]


@pytest.mark.asyncio
async def test_both_windows_and_a_window_with_no_counter(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    spent, idle = await _user(sessions), await _user(sessions)
    await _spend(sessions, spent)

    assert await _reset(sessions, spent, ("daily", "weekly"), actor_id=spent) == [
        QuotaWindowReset(window="daily", window_start=TODAY, tokens_cleared=700),
        QuotaWindowReset(window="weekly", window_start=THIS_WEEK, tokens_cleared=900),
    ]
    # Nothing used yet: audited as 0 cleared, no counter created.
    assert await _reset(sessions, idle, ("daily",), actor_id=spent) == [
        QuotaWindowReset(window="daily", window_start=TODAY, tokens_cleared=0)
    ]
    assert await _counters(sessions, idle) == {}


@pytest.mark.asyncio
async def test_an_unknown_user_is_404_and_nothing_is_written(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    actor_id = await _user(sessions)

    with pytest.raises(UserNotFoundError):
        await _reset(sessions, "user_missing", ("daily",), actor_id=actor_id)

    async with sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(UserTokenQuotaReset)
                .where(UserTokenQuotaReset.reset_by == actor_id)
            )
        ) == 0
