"""
E2E: rate-limit and token-quota enforcement, over real HTTP and real
Postgres, and the counters' atomic upserts under concurrency.

Both checks (api/dependencies/rate_limit.py::enforce_usage_limits:
RequestRateLimiter, then TokenQuotaService) run as a FastAPI dependency
BEFORE POST /chat dispatches to the orchestrator -- so a request that
trips either limit never reaches the planner/agent at all. That means
this test needs no LLM mocking: the real counter repositories
(user_request_rate_counters, user_token_quota_usage; real Postgres,
atomic upserts) seed each user's bucket to the boundary, then one real,
unmocked HTTP request over that boundary confirms the real enforcement
path end to end.

Requires the real Postgres/Redis docker compose services running
(`./setup.sh --install --dependency postgres
--dependency redis`). Run via `make test-e2e`.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient

from adapters.persistence.sqlalchemy.repositories.user_request_rate_counter import (
    UserRequestRateCounterRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    QuotaCounterKey,
    UserTokenQuotaUsageRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from config.settings import get_settings
from core.constants import ERROR_RATE_LIMIT_EXCEEDED, ERROR_USAGE_LIMIT_REACHED
from core.quota import QUOTA_WINDOWS, window_start

# tests/conftest.py's pytest_collection_modifyitems auto-tags every
# test under tests/e2e/ with the "e2e" marker — no pytestmark needed
# here, matching the existing unit/smoke convention.


async def _register_and_login(e2e_client: AsyncClient) -> dict:
    email = f"e2e-quota-{uuid.uuid4().hex[:16]}@example.com"
    password = "Str0ng-E2E-Passw0rd!"

    register_response = await e2e_client.post(
        "/api/v1/users",
        json={
            "email": email,
            "password": password,
            "confirm_password": password,
            "first_name": "E2E",
            "last_name": "Quota",
        },
    )
    assert register_response.status_code == 201, register_response.text
    user_id = register_response.json()["data"]["id"]

    login_response = await e2e_client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": password},
    )
    assert login_response.status_code == 200, login_response.text
    login_body = login_response.json()
    access_token = (
        login_body["data"]["access_token"]
        if "data" in login_body and login_body["data"]
        else login_body["access_token"]
    )

    return {"user_id": user_id, "headers": {"Authorization": f"Bearer {access_token}"}}


async def _create_conversation(e2e_client: AsyncClient, headers: dict) -> str:
    response = await e2e_client.post(
        "/api/v1/conversations",
        json={},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


@pytest.mark.asyncio
async def test_rate_limit_and_token_quota_are_enforced_with_real_429s(
    e2e_client: AsyncClient,
) -> None:
    settings = get_settings().rate_limit
    assert settings.RATE_LIMIT_ENABLED, (
        "RATE_LIMIT_ENABLED is False in this environment -- this test "
        "verifies real enforcement and needs it on."
    )

    # ==============================================================
    # 1. Per-minute request-rate limit -> 429 RATE_LIMIT_EXCEEDED.
    # ==============================================================
    rate_limit_user = await _register_and_login(e2e_client)
    rate_limit_conversation_id = await _create_conversation(e2e_client, rate_limit_user["headers"])

    minute_window = datetime.now(UTC).replace(second=0, microsecond=0)

    async with session_factory() as session:
        repository = UserRequestRateCounterRepository(session=session)
        # Real production code path, called the same number of times
        # RATE_LIMIT_REQUESTS_PER_MINUTE legitimate requests would --
        # brings the bucket to exactly the limit, not over it.
        for _ in range(settings.RATE_LIMIT_REQUESTS_PER_MINUTE):
            await repository.increment(
                user_id=rate_limit_user["user_id"],
                window_start=minute_window,
            )
        await session.commit()

    over_limit_response = await e2e_client.post(
        "/api/v1/chat",
        data={
            "conversation_id": rate_limit_conversation_id,
            "message": "One request over the limit.",
        },
        headers=rate_limit_user["headers"],
    )

    assert over_limit_response.status_code == 429, over_limit_response.text
    assert (
        over_limit_response.json()["error"]["code"] == ERROR_RATE_LIMIT_EXCEEDED
    ), over_limit_response.text

    # ==============================================================
    # 2. Daily token quota -> 429 USAGE_LIMIT_REACHED.
    #
    # A separate user/conversation: this must fail on the QUOTA check
    # specifically, so its own per-minute bucket must still be well
    # under the limit.
    # ==============================================================
    quota_user = await _register_and_login(e2e_client)
    quota_conversation_id = await _create_conversation(e2e_client, quota_user["headers"])

    now = datetime.now(UTC)
    today = window_start("daily", now, settings.quota_timezone)

    async with session_factory() as session:
        # The default member limit: TOKEN_QUOTA_DAILY (quota.limits unset).
        await UserTokenQuotaUsageRepository(session=session).add_tokens(
            {QuotaCounterKey(quota_user["user_id"], "daily", today): settings.TOKEN_QUOTA_DAILY},
            now=now,
        )
        await session.commit()

    over_quota_response = await e2e_client.post(
        "/api/v1/chat",
        data={
            "conversation_id": quota_conversation_id,
            "message": "One request over the daily token quota.",
        },
        headers=quota_user["headers"],
    )

    assert over_quota_response.status_code == 429, over_quota_response.text
    error = over_quota_response.json()["error"]
    assert error["code"] == ERROR_USAGE_LIMIT_REACHED, over_quota_response.text
    assert error["details"]["quota_window"] == "daily"
    assert error["details"]["limit"] == settings.TOKEN_QUOTA_DAILY
    assert int(over_quota_response.headers["Retry-After"]) >= 1


@pytest.mark.asyncio
async def test_concurrent_counter_updates_lose_nothing(e2e_client: AsyncClient) -> None:
    """
    Many writers adding to one user's counters at once, each in its own
    session and transaction (as concurrent turns' recorder batches and
    requests would): every token and every request is counted.
    """

    user = await _register_and_login(e2e_client)
    user_id = user["user_id"]
    now = datetime.now(UTC)
    tz = get_settings().rate_limit.quota_timezone
    starts = {window: window_start(window, now, tz) for window in QUOTA_WINDOWS}
    minute = now.replace(second=0, microsecond=0)
    writers = 40

    async def add_tokens(tokens: int) -> None:
        async with session_factory() as session:
            await UserTokenQuotaUsageRepository(session=session).add_tokens(
                {
                    QuotaCounterKey(user_id, window, start): tokens
                    for window, start in starts.items()
                },
                now=now,
            )
            await session.commit()

    async def count_request() -> int:
        async with session_factory() as session:
            count = await UserRequestRateCounterRepository(session=session).increment(
                user_id=user_id, window_start=minute
            )
            await session.commit()
            return count

    await asyncio.gather(*(add_tokens(tokens) for tokens in range(1, writers + 1)))
    counts = await asyncio.gather(*(count_request() for _ in range(writers)))

    expected = writers * (writers + 1) // 2
    async with session_factory() as session:
        used = await UserTokenQuotaUsageRepository(session=session).used(
            user_id=user_id, starts=starts
        )
    assert used == {"daily": expected, "weekly": expected}
    # Each increment saw its own count: no two requests shared a number.
    assert sorted(counts) == list(range(1, writers + 1))
