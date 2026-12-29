"""
core.quota: the window boundaries in USAGE_QUOTA_TIMEZONE, the limit a
user gets, and the warning.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from core import quota
from core.quota import (
    QuotaLimit,
    QuotaStatus,
    QuotaWindowStatus,
    counts_toward_quota,
    limit_for,
    resets_at,
    window_start,
)

KOLKATA = ZoneInfo("Asia/Kolkata")  # UTC+05:30, no DST

# Sunday 2026-01-04 23:59:59 and Monday 2026-01-05 00:00:00 in Kolkata.
SUNDAY_LAST_SECOND = datetime(2026, 1, 4, 18, 29, 59, tzinfo=UTC)
MONDAY_MIDNIGHT = datetime(2026, 1, 4, 18, 30, tzinfo=UTC)


def test_the_day_turns_at_kolkata_midnight_not_utc_midnight() -> None:
    assert window_start("daily", SUNDAY_LAST_SECOND, KOLKATA) == date(2026, 1, 4)
    assert window_start("daily", MONDAY_MIDNIGHT, KOLKATA) == date(2026, 1, 5)
    # 20:00 UTC on the 4th is already the 5th in Kolkata.
    assert window_start("daily", datetime(2026, 1, 4, 20, tzinfo=UTC), KOLKATA) == date(2026, 1, 5)


def test_the_week_turns_at_kolkata_monday_midnight() -> None:
    assert window_start("weekly", SUNDAY_LAST_SECOND, KOLKATA) == date(2025, 12, 29)
    assert window_start("weekly", MONDAY_MIDNIGHT, KOLKATA) == date(2026, 1, 5)


def test_a_week_spanning_new_year_starts_on_its_monday() -> None:
    thursday = datetime(2026, 1, 1, 6, tzinfo=UTC)

    assert window_start("weekly", thursday, KOLKATA) == date(2025, 12, 29)


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        ("daily", datetime(2026, 1, 5, tzinfo=KOLKATA)),
        ("weekly", datetime(2026, 1, 5, tzinfo=KOLKATA)),
    ],
)
def test_both_windows_reset_at_the_monday_midnight_that_follows(
    window: str, expected: datetime
) -> None:
    reset = resets_at(window, SUNDAY_LAST_SECOND, KOLKATA)  # type: ignore[arg-type]

    assert reset == expected
    assert reset == MONDAY_MIDNIGHT


def test_a_window_that_just_started_resets_a_full_period_later() -> None:
    assert resets_at("daily", MONDAY_MIDNIGHT, KOLKATA) == datetime(2026, 1, 6, tzinfo=KOLKATA)
    assert resets_at("weekly", MONDAY_MIDNIGHT, KOLKATA) == datetime(2026, 1, 12, tzinfo=KOLKATA)


@pytest.mark.parametrize(
    ("provider", "user_id", "counts"),
    [
        ("groq", "user_1", True),
        ("xai", "user_1", True),
        ("local", "user_1", False),
        ("groq", None, False),
    ],
)
def test_only_remote_calls_made_for_a_user_count(
    provider: str, user_id: str | None, counts: bool
) -> None:
    assert counts_toward_quota(provider=provider, user_id=user_id) is counts


def test_the_installed_exemptions_decide_not_the_provider_s_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quota, "_exempt", lambda: frozenset({"basement"}))
    assert not counts_toward_quota(provider="basement", user_id="user_1")
    assert counts_toward_quota(provider="local", user_id="user_1")
    # One the spec no longer has: counted, never silently free.
    assert counts_toward_quota(provider="retired", user_id="user_1")


ROLE_LIMITS = {
    "member": QuotaLimit(daily_tokens=100, weekly_tokens=500),
    "reader": QuotaLimit(daily_tokens=50, weekly_tokens=1_000),
    "admin": QuotaLimit(daily_tokens=None, weekly_tokens=None),
}


def _limit(roles: tuple[str, ...], overrides: dict[str, dict[str, int | None]] | None = None):
    return limit_for(
        user_id="user_1",
        roles=roles,
        role_limits=ROLE_LIMITS,
        user_overrides=overrides or {},
        default_role="member",
    )


def test_several_roles_give_the_most_permissive_limit_per_window() -> None:
    assert _limit(("member", "reader")) == QuotaLimit(daily_tokens=100, weekly_tokens=1_000)


def test_unlimited_wins_over_any_number() -> None:
    assert _limit(("member", "admin")) == QuotaLimit(daily_tokens=None, weekly_tokens=None)


def test_a_role_with_no_limit_listed_takes_the_default_role_s() -> None:
    assert _limit(("auditor",)) == ROLE_LIMITS["member"]


def test_an_override_replaces_only_the_windows_it_names() -> None:
    assert _limit(("member",), {"user_1": {"daily_tokens": 7}}) == QuotaLimit(
        daily_tokens=7, weekly_tokens=500
    )


def test_an_override_can_make_a_window_unlimited_or_tighter_than_the_role() -> None:
    limit = _limit(("admin",), {"user_1": {"daily_tokens": 10, "weekly_tokens": None}})

    assert limit == QuotaLimit(daily_tokens=10, weekly_tokens=None)


def test_another_user_s_override_does_not_apply() -> None:
    assert _limit(("member",), {"user_2": {"daily_tokens": 7}}) == ROLE_LIMITS["member"]


def _window(window: str, used: int, limit: int | None) -> QuotaWindowStatus:
    return QuotaWindowStatus(
        window=window,  # type: ignore[arg-type]
        used=used,
        limit=limit,
        resets_at=MONDAY_MIDNIGHT,
    )


def test_a_window_is_reached_at_its_limit_and_never_when_unlimited() -> None:
    assert _window("daily", 100, 100).reached
    assert not _window("daily", 99, 100).reached
    assert not _window("daily", 10**9, None).reached


def test_the_warning_starts_at_80_percent() -> None:
    below = QuotaStatus(daily=_window("daily", 79, 100), weekly=_window("weekly", 0, 1_000))
    at = QuotaStatus(daily=_window("daily", 80, 100), weekly=_window("weekly", 0, 1_000))

    assert below.warning() is None
    assert at.warning() == at.daily


def test_the_warning_names_the_window_most_used_against_its_limit() -> None:
    status = QuotaStatus(daily=_window("daily", 80, 100), weekly=_window("weekly", 950, 1_000))

    assert status.warning() == status.weekly


def test_plus_adds_the_turn_s_tokens_to_both_windows() -> None:
    status = QuotaStatus(daily=_window("daily", 70, 100), weekly=_window("weekly", 70, None))

    after = status.plus(30)

    assert (after.daily.used, after.weekly.used) == (100, 100)
    assert after.daily.reached
    assert after.warning() == after.daily


def test_the_payload_names_the_window_and_its_reset() -> None:
    assert _window("weekly", 900, 1_000).to_payload() == {
        "quota_window": "weekly",
        "used": 900,
        "limit": 1_000,
        "resets_at": "2026-01-04T18:30:00+00:00",
    }
