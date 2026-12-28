"""
Prune old token usage rows. Nothing runs this on a schedule: an operator
runs `make token-usage-prune` (a dry run) and `make token-usage-prune
CONFIRM=1` (deletes), e.g. from cron.

- llm_call_token_usage: calls made more than TOKEN_USAGE_RETENTION_DAYS
  (default 90) days ago.
- user_token_quota_usage: quota windows that started more than 8 weeks
  ago (no window that can still apply, and two months for reports).
- user_request_rate_counters: minutes more than a day old (the limit only
  reads the current minute).

Idempotent: a second run deletes nothing new. Runs as the app's runtime
role (session_factory), which may DELETE these tables.

Directly (from services/juris-api, PYTHONPATH=src, DB_* pointing at the
database): python scripts/python/prune_token_usage.py [--yes]
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_request_rate_counter import (
    UserRequestRateCounterRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    UserTokenQuotaUsageRepository,
)

QUOTA_COUNTER_RETENTION = timedelta(weeks=8)
RATE_COUNTER_RETENTION = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class PruneCutoffs:
    calls_before: datetime
    quota_windows_before: date
    rate_minutes_before: datetime


@dataclass(frozen=True, slots=True)
class PruneCounts:
    calls: int
    quota_counters: int
    rate_counters: int


def cutoffs(*, now: datetime, retention_days: int) -> PruneCutoffs:
    return PruneCutoffs(
        calls_before=now - timedelta(days=retention_days),
        quota_windows_before=(now - QUOTA_COUNTER_RETENTION).date(),
        rate_minutes_before=now - RATE_COUNTER_RETENTION,
    )


async def prune(
    session_factory: Callable[[], AsyncSession], limits: PruneCutoffs, *, delete: bool
) -> PruneCounts:
    """Count (dry run) or delete the rows past each cutoff, in one transaction."""

    async with session_factory() as session:
        calls = LLMCallTokenUsageRepository(session=session)
        quota = UserTokenQuotaUsageRepository(session=session)
        rate = UserRequestRateCounterRepository(session=session)
        if not delete:
            counts = PruneCounts(
                calls=await calls.count_before(limits.calls_before),
                quota_counters=await quota.count_before(limits.quota_windows_before),
                rate_counters=await rate.count_before(limits.rate_minutes_before),
            )
            await session.rollback()
            return counts
        counts = PruneCounts(
            calls=await calls.delete_before(limits.calls_before),
            quota_counters=await quota.delete_before(limits.quota_windows_before),
            rate_counters=await rate.delete_before(limits.rate_minutes_before),
        )
        await session.commit()
        return counts


async def main(*, delete: bool) -> None:
    from adapters.persistence.sqlalchemy.session import session_factory
    from config.settings import get_settings

    retention_days = get_settings().rate_limit.TOKEN_USAGE_RETENTION_DAYS
    limits = cutoffs(now=datetime.now(UTC), retention_days=retention_days)
    counts = await prune(session_factory, limits, delete=delete)

    verb = "Deleted" if delete else "Would delete (dry run; CONFIRM=1 to delete)"
    print(f"{verb}:")
    print(
        f"  llm_call_token_usage        {counts.calls:>8,}  "
        f"(calls before {limits.calls_before:%Y-%m-%d %H:%M} UTC, "
        f"TOKEN_USAGE_RETENTION_DAYS={retention_days})"
    )
    print(
        f"  user_token_quota_usage      {counts.quota_counters:>8,}  "
        f"(windows starting before {limits.quota_windows_before})"
    )
    print(
        f"  user_request_rate_counters  {counts.rate_counters:>8,}  "
        f"(minutes before {limits.rate_minutes_before:%Y-%m-%d %H:%M} UTC)"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--yes", action="store_true", help="delete (default: dry run)")
    asyncio.run(main(delete=parser.parse_args().yes))
