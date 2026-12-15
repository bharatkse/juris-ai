"""
Per-user daily and weekly token quotas (core/quota.py): the check at turn
start, the warning at turn end, and the status the usage page shows.

The counters are written by TokenUsageRecorder as each call is recorded;
this service only reads them. The quota is a soft cap: it is checked once,
before a turn's first LLM call, and a turn that started always finishes,
so the turn that crosses a limit may overshoot it.

Fail-open: a counter read that fails logs a warning and
juris_ai_token_quota_errors_total{operation="read"}, and the turn goes on
without the quota. Never fail a chat because of quota bookkeeping.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    UserTokenQuotaUsageRepository,
)
from config.settings import get_settings
from core.constants import DEFAULT_USER_ROLE
from core.exceptions.rate_limit import UsageLimitReachedError
from core.quota import (
    QUOTA_WINDOWS,
    WARNING_FRACTION,
    QuotaLimit,
    QuotaStatus,
    QuotaWindowStatus,
    limit_for,
    resets_at,
    window_start,
)
from core.runtime_config import RuntimeConfig, current_runtime_config

logger = get_logger(__name__)

Clock = Callable[[], datetime]


def _now() -> datetime:
    return datetime.now(UTC)


class TokenQuotaService:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        config: Callable[[], RuntimeConfig] = current_runtime_config,
        clock: Clock = _now,
    ) -> None:
        # Reads use a session of their own: a failed read must not leave
        # the request's session unusable for the turn that follows.
        self._session_factory = session_factory
        self._config = config
        self._clock = clock

    # -- limits --------------------------------------------------------------

    def limit_for(self, *, user_id: str, roles: Iterable[str]) -> QuotaLimit:
        config = self._config()
        return limit_for(
            user_id=user_id,
            roles=roles,
            role_limits=config.quota_limits,
            user_overrides=config.quota_user_overrides,
            default_role=DEFAULT_USER_ROLE,
        )

    @staticmethod
    def request_token_quota() -> int | None:
        """
        The most tokens one request may use (TOKEN_QUOTA_PER_REQUEST), or
        None when rate limiting is off. Enforced before each LLM call
        (core.usage), unlike the daily and weekly quotas.
        """

        settings = get_settings().rate_limit
        return settings.TOKEN_QUOTA_PER_REQUEST if settings.RATE_LIMIT_ENABLED else None

    # -- reads ---------------------------------------------------------------

    async def status(self, *, user_id: str, roles: Iterable[str]) -> QuotaStatus:
        """The user's daily and weekly windows now. Raises if the counters can't be read."""

        now = self._clock()
        tz = get_settings().rate_limit.quota_timezone
        starts = {window: window_start(window, now, tz) for window in QUOTA_WINDOWS}
        async with self._session_factory() as session:
            used = await UserTokenQuotaUsageRepository(session=session).used(
                user_id=user_id, starts=starts
            )
        limit = self.limit_for(user_id=user_id, roles=roles)
        daily, weekly = (
            QuotaWindowStatus(
                window=window,
                used=used[window],
                limit=limit.for_window(window),
                resets_at=resets_at(window, now, tz),
            )
            for window in QUOTA_WINDOWS
        )
        return QuotaStatus(daily=daily, weekly=weekly)

    async def read(self, *, user_id: str, roles: Iterable[str]) -> QuotaStatus | None:
        """
        The user's windows now, as the base of a turn-end warning, or None
        when there is no quota to apply: rate limiting off, or the counters
        couldn't be read (fail-open: a warning log and
        juris_ai_token_quota_errors_total{operation="read"}). Never raises.
        """

        if not get_settings().rate_limit.RATE_LIMIT_ENABLED:
            return None
        try:
            return await self.status(user_id=user_id, roles=roles)
        except Exception as exc:
            metrics.record_token_quota_error(operation="read")
            logger.warning(
                "Token quota counters unreadable; the turn goes on without the quota.",
                extra={
                    "operation": "token_quota_read",
                    "user_id": user_id,
                    "error_type": type(exc).__name__,
                },
            )
            return None

    async def check(self, *, user_id: str, roles: Iterable[str]) -> QuotaStatus | None:
        """
        At turn start, before any LLM call: raise UsageLimitReachedError
        when a window's limit is used up. Returns the status read (the base
        of the turn-end warning), or None when there is no quota to apply
        (see read()).
        """

        status = await self.read(user_id=user_id, roles=roles)
        if status is None:
            return None

        reached = [window for window in status.windows if window.reached]
        if reached:
            # When both are reached, the user can send again only once the
            # later one resets.
            blocking = max(reached, key=lambda window: window.resets_at)
            metrics.record_token_quota_rejection(quota=blocking.window)
            logger.warning(
                "Token quota reached.",
                extra={
                    "operation": "token_quota_check",
                    "user_id": user_id,
                    "quota_window": blocking.window,
                    "used": blocking.used,
                    "limit": blocking.limit,
                },
            )
            seconds = (blocking.resets_at - self._clock()).total_seconds()
            raise UsageLimitReachedError(
                window=blocking.window,
                limit=blocking.limit or 0,
                used=blocking.used,
                resets_at=blocking.resets_at,
                retry_after_seconds=max(1, math.ceil(seconds)),
            )
        return status

    # -- turn end ------------------------------------------------------------

    @staticmethod
    def turn_warning(
        *, start: QuotaStatus | None, turn_tokens: int, user_id: str
    ) -> QuotaWindowStatus | None:
        """
        The usage_warning for a finished turn: the turn-start read plus the
        tokens this turn's counted calls used (no second read), so a turn
        that goes from 70% to 100% warns. None below WARNING_FRACTION, or
        when no quota applied to the turn.
        """

        if start is None:
            return None
        end = start.plus(turn_tokens)
        for before, after in zip(start.windows, end.windows, strict=True):
            if after.limit is None:
                continue
            threshold = WARNING_FRACTION * after.limit
            if before.used < threshold <= after.used:
                metrics.record_token_quota_threshold_crossed(
                    threshold="0.8", quota_window=after.window
                )
                logger.info(
                    "A turn took the user past 80% of a token quota window.",
                    extra={
                        "operation": "token_quota_warning",
                        "user_id": user_id,
                        "quota_window": after.window,
                        "used": after.used,
                        "limit": after.limit,
                    },
                )
        return end.warning()
