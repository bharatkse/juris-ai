"""
Per-user token quotas: daily and weekly fixed windows, their limits and
when they reset.

Windows are calendar periods in USAGE_QUOTA_TIMEZONE: a day starts at
00:00, a week at Monday 00:00, so "resets at" is predictable. A window is
identified by the local date it starts on (user_token_quota_usage.window_start).

Only calls made for a user count, to a provider whose spec says so
(counts_toward_quota in config/llm_providers.yaml; false for one we host
ourselves), whichever key they used (the stored shared key or the env var).
The others are recorded in llm_call_token_usage but never counted.

Limits come from the runtime settings quota.limits (per role) and
quota.user_overrides (per user, over the role's). None is unlimited.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Literal

QuotaWindow = Literal["daily", "weekly"]
QUOTA_WINDOWS: tuple[QuotaWindow, ...] = ("daily", "weekly")

# Share of a window's limit at which a chat response carries usage_warning.
WARNING_FRACTION = 0.8


# The providers whose calls don't count, from the provider spec (core can't
# read config: config/settings.py installs this). Without it, or for a
# provider the spec no longer has, every call counts.
_exempt: Callable[[], frozenset[str]] = frozenset


def install_quota_exemptions(providers: Callable[[], frozenset[str]]) -> None:
    global _exempt
    _exempt = providers


def quota_exempt_providers() -> frozenset[str]:
    return _exempt()


def quota_call(*, provider: str) -> bool:
    """A call of the kind quotas count: its provider isn't exempt."""

    return provider not in quota_exempt_providers()


def counts_toward_quota(*, provider: str, user_id: str | None) -> bool:
    return user_id is not None and quota_call(provider=provider)


def window_start(window: QuotaWindow, now: datetime, tz: tzinfo) -> date:
    """The local date the window containing ``now`` started on."""

    local = now.astimezone(tz).date()
    if window == "daily":
        return local
    return local - timedelta(days=local.weekday())


def resets_at(window: QuotaWindow, now: datetime, tz: tzinfo) -> datetime:
    """When the window containing ``now`` ends: the next local midnight or Monday."""

    start = window_start(window, now, tz)
    end = start + timedelta(days=1 if window == "daily" else 7)
    return datetime.combine(end, time.min, tzinfo=tz)


@dataclass(frozen=True, slots=True)
class QuotaLimit:
    """A role's or a user's limits; None is unlimited."""

    daily_tokens: int | None = None
    weekly_tokens: int | None = None

    def for_window(self, window: QuotaWindow) -> int | None:
        return self.daily_tokens if window == "daily" else self.weekly_tokens

    @classmethod
    def from_value(cls, value: Mapping[str, Any]) -> QuotaLimit:
        return cls(
            daily_tokens=value.get("daily_tokens"),
            weekly_tokens=value.get("weekly_tokens"),
        )

    def to_value(self) -> dict[str, int | None]:
        return {"daily_tokens": self.daily_tokens, "weekly_tokens": self.weekly_tokens}


def _most_permissive(limits: Iterable[int | None]) -> int | None:
    values = list(limits)
    if any(value is None for value in values):
        return None
    return max(value for value in values if value is not None)


def limit_for(
    *,
    user_id: str,
    roles: Iterable[str],
    role_limits: Mapping[str, QuotaLimit],
    user_overrides: Mapping[str, Mapping[str, int | None]],
    default_role: str,
) -> QuotaLimit:
    """
    The user's limits: the most permissive across their roles (None, i.e.
    unlimited, wins), a role not in role_limits taking default_role's;
    then each window the user's override names replaces the role limit.
    """

    fallback = role_limits.get(default_role, QuotaLimit())
    per_role = [role_limits.get(role, fallback) for role in roles] or [fallback]
    override = user_overrides.get(user_id, {})

    def pick(window: QuotaWindow) -> int | None:
        field = f"{window}_tokens"
        if field in override:
            return override[field]
        return _most_permissive(limit.for_window(window) for limit in per_role)

    return QuotaLimit(daily_tokens=pick("daily"), weekly_tokens=pick("weekly"))


@dataclass(frozen=True, slots=True)
class QuotaWindowStatus:
    window: QuotaWindow
    used: int
    limit: int | None
    resets_at: datetime

    @property
    def reached(self) -> bool:
        return self.limit is not None and self.used >= self.limit

    def warns(self) -> bool:
        return self.limit is not None and self.used >= WARNING_FRACTION * self.limit

    def to_payload(self) -> dict[str, Any]:
        """The usage_warning / limit object a chat response carries."""

        return {
            "quota_window": self.window,
            "used": self.used,
            "limit": self.limit,
            "resets_at": self.resets_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class QuotaStatus:
    """A user's daily and weekly windows, as read at turn start."""

    daily: QuotaWindowStatus
    weekly: QuotaWindowStatus

    @property
    def windows(self) -> tuple[QuotaWindowStatus, QuotaWindowStatus]:
        return (self.daily, self.weekly)

    def plus(self, tokens: int) -> QuotaStatus:
        """This status with ``tokens`` more used in both windows (a turn's counted tokens)."""

        def add(status: QuotaWindowStatus) -> QuotaWindowStatus:
            return QuotaWindowStatus(
                window=status.window,
                used=status.used + tokens,
                limit=status.limit,
                resets_at=status.resets_at,
            )

        return QuotaStatus(daily=add(self.daily), weekly=add(self.weekly))

    def warning(self) -> QuotaWindowStatus | None:
        """
        The window to warn about (at least WARNING_FRACTION used): the one
        most used relative to its limit, so a nearly spent week isn't
        hidden behind a day at 80%.
        """

        warned = [status for status in self.windows if status.warns()]
        if not warned:
            return None
        return max(warned, key=lambda status: status.used / (status.limit or 1))
