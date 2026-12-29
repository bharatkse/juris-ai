"""
Reads for the token usage e2e tests. The app's TokenUsageRecorder writes
in batches (about a second behind the call), so the reads that follow a
request wait for the expected value instead of reading once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TypeVar

from sqlalchemy import func, select

from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    UserTokenQuotaUsageRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from config.settings import get_settings
from core.quota import QUOTA_WINDOWS, QuotaWindow, window_start

T = TypeVar("T")

# Several batch windows: the recorder flushes about once a second.
WAIT_SECONDS = 10.0


async def eventually(read: Callable[[], Awaitable[T]], expected: T) -> T:
    """``read()`` once it returns ``expected``; its last value after WAIT_SECONDS."""

    deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
    while True:
        value = await read()
        if value == expected or asyncio.get_running_loop().time() > deadline:
            return value
        await asyncio.sleep(0.1)


async def quota_used(user_id: str) -> dict[QuotaWindow, int]:
    """The user's counted tokens in the current daily and weekly windows."""

    now = datetime.now(UTC)
    tz = get_settings().rate_limit.quota_timezone
    starts = {window: window_start(window, now, tz) for window in QUOTA_WINDOWS}
    async with session_factory() as session:
        return await UserTokenQuotaUsageRepository(session=session).used(
            user_id=user_id, starts=starts
        )


async def call_rows(user_id: str) -> list[LLMCallTokenUsage]:
    """The user's llm_call_token_usage rows, oldest first."""

    async with session_factory() as session:
        result = await session.scalars(
            select(LLMCallTokenUsage)
            .where(LLMCallTokenUsage.user_id == user_id)
            .order_by(LLMCallTokenUsage.created_at, LLMCallTokenUsage.id)
        )
        return list(result.all())


async def call_count(user_id: str) -> int:
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(LLMCallTokenUsage)
            .where(LLMCallTokenUsage.user_id == user_id)
        )
        return int(count or 0)
