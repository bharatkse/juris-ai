"""
TokenUsageReportService and RequestRateLimiter on the unit SQLite
database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
)
from application.services.request_rate_limit import RequestRateLimiter
from application.services.token_usage_report import TODAY_QUERIES_LIMIT, TokenUsageReportService
from config.settings import get_settings
from core.exceptions.rate_limit import RateLimitExceededError
from core.exceptions.token_usage import TokenUsageQueryNotFoundError
from core.token_usage import LLMCallTokenUsageDTO

# Kolkata 2026-01-07 05:00 is 2026-01-06 23:30 UTC: "today" starts at 18:30 UTC the day before.
NOW = datetime(2026, 1, 6, 23, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _kolkata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings().rate_limit, "USAGE_QUOTA_TIMEZONE", "Asia/Kolkata")


def _call(user_id: str, request_id: str, at: datetime) -> LLMCallTokenUsageDTO:
    return LLMCallTokenUsageDTO(
        user_id=user_id,
        conversation_id=None,
        request_id=request_id,
        role="query",
        provider="groq",
        model="m",
        status="ok",
        latency_ms=1,
        created_at=at,
        total_tokens=10,
    )


def _service(session: AsyncSession) -> TokenUsageReportService:
    quota = MagicMock()
    quota.status = AsyncMock(return_value="status")
    return TokenUsageReportService(session=session, token_quota=quota, clock=lambda: NOW)


@pytest.mark.asyncio
async def test_today_is_the_quota_time_zone_s_day(db_session: AsyncSession) -> None:
    user_id = f"user_{uuid.uuid4().hex}"
    await LLMCallTokenUsageRepository(session=db_session).add_many(
        [
            # 23:59 in Kolkata the day before: not today.
            _call(user_id, "req-yesterday", datetime(2026, 1, 6, 18, 29, tzinfo=UTC)),
            _call(user_id, "req-today", datetime(2026, 1, 6, 18, 31, tzinfo=UTC)),
        ]
    )

    usage = await _service(db_session).my_usage(user_id=user_id, role="member")

    assert usage.quota == "status"
    assert [query.request_id for query in usage.today_queries] == ["req-today"]
    assert usage.today_query_count == 1


@pytest.mark.asyncio
async def test_today_s_queries_are_capped_at_50_with_the_full_count(
    db_session: AsyncSession,
) -> None:
    user_id = f"user_{uuid.uuid4().hex}"
    await LLMCallTokenUsageRepository(session=db_session).add_many(
        [_call(user_id, f"req-{i}", datetime(2026, 1, 6, 19, i, tzinfo=UTC)) for i in range(55)]
    )

    usage = await _service(db_session).my_usage(user_id=user_id, role="member")

    assert len(usage.today_queries) == TODAY_QUERIES_LIMIT == 50
    assert usage.today_query_count == 55


@pytest.mark.asyncio
async def test_a_query_with_no_calls_is_404(db_session: AsyncSession) -> None:
    with pytest.raises(TokenUsageQueryNotFoundError) as raised:
        await _service(db_session).query_calls(request_id="req-none", offset=0, limit=20)

    assert raised.value.status_code == 404
    assert raised.value.error_code == "TOKEN_USAGE_QUERY_NOT_FOUND"


@pytest.mark.asyncio
async def test_the_request_rate_limit_allows_the_limit_then_429s(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings().rate_limit
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_REQUESTS_PER_MINUTE", 2)
    limiter = RequestRateLimiter(session=db_session)
    user_id = f"user_{uuid.uuid4().hex}"

    await limiter.check(user_id=user_id)
    await limiter.check(user_id=user_id)
    with pytest.raises(RateLimitExceededError) as raised:
        await limiter.check(user_id=user_id)

    assert raised.value.error_code == "RATE_LIMIT_EXCEEDED"
    # Another user has their own minute.
    await limiter.check(user_id=f"user_{uuid.uuid4().hex}")
