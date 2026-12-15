"""
TokenQuotaService: the check at turn start (429 before any LLM call, the
later reset when both windows are spent, fail-open) and the turn-end
warning, over real counters in the unit SQLite database.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import application.services.token_quota as token_quota_module
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    QuotaCounterKey,
    UserTokenQuotaUsageRepository,
)
from application.services.token_quota import TokenQuotaService
from config.settings import get_settings
from core.exceptions.rate_limit import UsageLimitReachedError
from core.quota import QuotaLimit, QuotaStatus, QuotaWindowStatus
from core.runtime_config import RuntimeConfig

KOLKATA = ZoneInfo("Asia/Kolkata")
# Wednesday 2026-01-07 12:00 in Kolkata: the day started 2026-01-07, the week 2026-01-05.
NOW = datetime(2026, 1, 7, 6, 30, tzinfo=UTC)
TODAY = date(2026, 1, 7)
THIS_WEEK = date(2026, 1, 5)


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _kolkata(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().rate_limit
    monkeypatch.setattr(settings, "USAGE_QUOTA_TIMEZONE", "Asia/Kolkata")
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)


def _user() -> str:
    return f"user_{uuid.uuid4().hex}"


def _service(
    sessions: Callable[[], AsyncSession],
    *,
    limits: dict[str, QuotaLimit] | None = None,
    overrides: dict[str, dict[str, int | None]] | None = None,
) -> TokenQuotaService:
    config = RuntimeConfig(
        quota_limits=limits or {"member": QuotaLimit(daily_tokens=1_000, weekly_tokens=5_000)},
        quota_user_overrides=overrides or {},
    )
    return TokenQuotaService(session_factory=sessions, config=lambda: config, clock=lambda: NOW)


async def _spend(
    sessions: async_sessionmaker[AsyncSession], user_id: str, *, today: int, week: int
) -> None:
    async with sessions() as session:
        await UserTokenQuotaUsageRepository(session=session).add_tokens(
            {
                QuotaCounterKey(user_id=user_id, window="daily", window_start=TODAY): today,
                QuotaCounterKey(user_id=user_id, window="weekly", window_start=THIS_WEEK): week,
            },
            now=NOW,
        )
        await session.commit()


@pytest.mark.asyncio
async def test_below_the_limits_the_check_returns_the_status_read(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _user()
    await _spend(sessions, user_id, today=400, week=1_200)

    status = await _service(sessions).check(user_id=user_id, roles=("member",))

    assert status is not None
    assert (status.daily.used, status.daily.limit) == (400, 1_000)
    assert (status.weekly.used, status.weekly.limit) == (1_200, 5_000)
    assert status.daily.resets_at == datetime(2026, 1, 8, tzinfo=KOLKATA)
    assert status.weekly.resets_at == datetime(2026, 1, 12, tzinfo=KOLKATA)


@pytest.mark.asyncio
async def test_a_spent_day_is_a_429_with_details_and_retry_after(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _user()
    await _spend(sessions, user_id, today=1_000, week=1_000)

    with (
        patch.object(token_quota_module.metrics, "record_token_quota_rejection") as rejected,
        pytest.raises(UsageLimitReachedError) as raised,
    ):
        await _service(sessions).check(user_id=user_id, roles=("member",))

    error = raised.value
    assert error.status_code == 429
    assert error.error_code == "USAGE_LIMIT_REACHED"
    assert error.details == {
        "quota_window": "daily",
        "limit": 1_000,
        "used": 1_000,
        "resets_at": "2026-01-08T00:00:00+05:30",
    }
    # Kolkata noon to midnight.
    assert error.headers == {"Retry-After": str(12 * 3600)}
    rejected.assert_called_once_with(quota="daily")


@pytest.mark.asyncio
async def test_with_both_windows_spent_the_later_reset_is_reported(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _user()
    await _spend(sessions, user_id, today=1_000, week=5_000)

    with pytest.raises(UsageLimitReachedError) as raised:
        await _service(sessions).check(user_id=user_id, roles=("member",))

    assert raised.value.details["quota_window"] == "weekly"
    assert raised.value.details["resets_at"] == "2026-01-12T00:00:00+05:30"
    # Wednesday noon to Monday midnight.
    assert raised.value.headers == {"Retry-After": str((4 * 24 + 12) * 3600)}


@pytest.mark.asyncio
async def test_yesterday_s_tokens_do_not_count_today(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _user()
    async with sessions() as session:
        await UserTokenQuotaUsageRepository(session=session).add_tokens(
            {QuotaCounterKey(user_id=user_id, window="daily", window_start=date(2026, 1, 6)): 999},
            now=NOW,
        )
        await session.commit()

    status = await _service(sessions).check(user_id=user_id, roles=("member",))

    assert status is not None
    assert status.daily.used == 0


@pytest.mark.asyncio
async def test_an_override_lifts_the_role_limit(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = _user()
    await _spend(sessions, user_id, today=1_000, week=1_000)

    status = await _service(sessions, overrides={user_id: {"daily_tokens": None}}).check(
        user_id=user_id, roles=("member",)
    )

    assert status is not None
    assert status.daily.limit is None


@pytest.mark.asyncio
async def test_unreadable_counters_fail_open_with_the_metric(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    broken = MagicMock(side_effect=RuntimeError("db down"))
    service = TokenQuotaService(session_factory=broken, clock=lambda: NOW)

    with patch.object(token_quota_module.metrics, "record_token_quota_error") as errors:
        assert await service.check(user_id=_user(), roles=("member",)) is None

    errors.assert_called_once_with(operation="read")


@pytest.mark.asyncio
async def test_with_rate_limiting_off_nothing_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings().rate_limit, "RATE_LIMIT_ENABLED", False)
    never = MagicMock(side_effect=AssertionError("read"))

    assert await TokenQuotaService(session_factory=never).check(user_id="u", roles=()) is None
    assert TokenQuotaService.request_token_quota() is None


def _status(daily: int, weekly: int) -> QuotaStatus:
    reset = datetime(2026, 1, 8, tzinfo=KOLKATA)
    return QuotaStatus(
        daily=QuotaWindowStatus(window="daily", used=daily, limit=1_000, resets_at=reset),
        weekly=QuotaWindowStatus(window="weekly", used=weekly, limit=5_000, resets_at=reset),
    )


def test_the_turn_warning_counts_this_turn_s_tokens() -> None:
    with patch.object(
        token_quota_module.metrics, "record_token_quota_threshold_crossed"
    ) as crossed:
        warning = TokenQuotaService.turn_warning(
            start=_status(700, 700), turn_tokens=150, user_id="u"
        )

    assert warning is not None
    assert (warning.window, warning.used) == ("daily", 850)
    crossed.assert_called_once_with(threshold="0.8", quota_window="daily")


def test_a_turn_already_past_80_percent_warns_without_a_second_crossing() -> None:
    with patch.object(
        token_quota_module.metrics, "record_token_quota_threshold_crossed"
    ) as crossed:
        warning = TokenQuotaService.turn_warning(
            start=_status(900, 900), turn_tokens=10, user_id="u"
        )

    assert warning is not None
    crossed.assert_not_called()


def test_no_warning_below_80_percent_or_without_a_start_read() -> None:
    assert (
        TokenQuotaService.turn_warning(start=_status(10, 10), turn_tokens=10, user_id="u") is None
    )
    assert TokenQuotaService.turn_warning(start=None, turn_tokens=10**9, user_id="u") is None
