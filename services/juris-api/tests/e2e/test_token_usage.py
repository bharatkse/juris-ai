"""
E2E: a real chat turn's LLM calls reach llm_call_token_usage, one row per
call, and the remote calls' tokens reach the user's daily and weekly
quota counters (user_token_quota_usage), so the quota is enforced from
real traffic.

The provider calls themselves are stubbed one level down, at each
client's _generate(), so the real LLMClient.generate() -- which reports
every call to the app's TokenUsageRecorder -- runs for the planner and
the agent. The harmful-content judge stays stubbed above that level
(hermetic_llm), so it isn't recorded here.

Requires the real Postgres/Redis services with migrations applied. Run via
`make test-e2e`.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, select, update

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.openai_compatible import OpenAICompatibleClient
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_token_quota_reset import UserTokenQuotaReset
from adapters.persistence.sqlalchemy.session import session_factory
from application.services.token_quota import TokenQuotaService
from config.settings import get_settings
from core.constants import ERROR_USAGE_LIMIT_REACHED
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO, LLMTokenUsageDTO
from core.llm_roles import LLMRoleConfig
from core.quota import QuotaLimit, quota_call
from core.runtime_config import RuntimeConfig
from tests.e2e.token_usage_helpers import call_count, call_rows, eventually, quota_used
from wiring.llm_turn_config import UserTurnConfig

# Captured at import, before the hermetic_llm fixture replaces it.
REAL_GENERATE = LLMClient.generate

PLANNER_USAGE = LLMTokenUsageDTO(prompt_tokens=1000, completion_tokens=200, total_tokens=1200)
AGENT_USAGE = LLMTokenUsageDTO(prompt_tokens=700, completion_tokens=100, total_tokens=800)

PLAN = {
    "intent": "general",
    "mode": "sequential",
    "steps": [
        {
            "id": "step-1",
            "agent": "legal",
            "instruction": "Answer the question.",
            "depends_on": [],
            "stage": 1,
            "arguments": {},
        }
    ],
    "metadata": {},
}
DECISION = {
    "decision_type": "final",
    "final_response": "An FIR is the first information report of a cognizable offence.",
}


class _Provider:
    """Stands in for Groq and Ollama; records every call it answers."""

    def __init__(self) -> None:
        # (response schema, provider, total tokens) per call.
        self.calls: list[tuple[str | None, str, int]] = []

    async def generate(self, client: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        schema = (request.response_format or {}).get("json_schema", {}).get("name")
        if schema == "ExecutionPlanResponseSchema":
            content, usage = PLAN, PLANNER_USAGE
        else:
            content, usage = DECISION, AGENT_USAGE
        self.calls.append((schema, client.provider, usage.total_tokens or 0))

        return LLMResponseDTO(
            content=json.dumps(content),
            provider=client.provider,
            model=client.model,
            usage=usage,
        )

    @property
    def total(self) -> int:
        return sum(tokens for _, _, tokens in self.calls)

    @property
    def counted(self) -> int:
        """What the quota counts: the remote providers' calls only."""

        return sum(tokens for _, provider, tokens in self.calls if quota_call(provider=provider))


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> _Provider:
    provider = _Provider()

    async def _generate(self, *, request):
        return await provider.generate(self, request=request)

    monkeypatch.setattr(LLMClient, "generate", REAL_GENERATE)
    monkeypatch.setattr(OpenAICompatibleClient, "_generate", _generate)
    monkeypatch.setattr(LocalLLMClient, "_generate", _generate)
    return provider


def _limit(monkeypatch: pytest.MonkeyPatch, *, daily: int | None, weekly: int | None) -> None:
    """Every user's limits, as quota.limits / quota.user_overrides would set them."""

    monkeypatch.setattr(
        TokenQuotaService,
        "limit_for",
        lambda self, *, user_id, roles: QuotaLimit(daily_tokens=daily, weekly_tokens=weekly),
    )


@pytest.fixture(autouse=True)
def _turns_on_groq(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Both roles on Groq, so the turn's calls count toward the quota (the
    default is the local model, whose calls never count). The calls stay
    stubbed by ``provider``: no key is used.
    """

    resolve = UserTurnConfig.__call__
    role = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")

    async def on_groq(self: UserTurnConfig) -> RuntimeConfig:
        return replace(await resolve(self), llm_routing=role, llm_query=role)

    monkeypatch.setattr(UserTurnConfig, "__call__", on_groq)


@pytest.fixture(autouse=True)
def _rate_limit_on() -> None:
    assert get_settings().rate_limit.RATE_LIMIT_ENABLED, "these tests need RATE_LIMIT_ENABLED"


async def _assert_recorded(user_id: str, request_id: str, provider: _Provider) -> None:
    assert await eventually(lambda: call_count(user_id), len(provider.calls)) == len(provider.calls)
    rows = await call_rows(user_id)
    # One row per call, all on the turn's request id, summing to what the
    # provider answered.
    assert {row.request_id for row in rows} == {request_id}
    assert sum(row.total_tokens or 0 for row in rows) == provider.total
    assert sorted(row.provider for row in rows) == sorted(p for _, p, _ in provider.calls)
    expected = {"daily": provider.counted, "weekly": provider.counted}
    assert await eventually(lambda: quota_used(user_id), expected) == expected


async def test_a_chat_turn_records_each_call_and_counts_the_remote_ones(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
) -> None:
    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": "What is an FIR?"},
        headers=registered_user["headers"],
    )

    assert response.status_code == 200, response.text
    # The planner and at least one agent call went through the real
    # LLMClient.generate().
    assert "ExecutionPlanResponseSchema" in [schema for schema, _, _ in provider.calls]
    assert len(provider.calls) >= 2
    assert "usage_warning" not in response.json()["data"]

    await _assert_recorded(registered_user["user_id"], response.headers["X-Request-ID"], provider)


async def test_a_streamed_turn_records_the_same_way(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
) -> None:
    async with e2e_client.stream(
        "POST",
        "/api/v1/chat/stream",
        data={"conversation_id": conversation_id, "message": "What is an FIR?"},
        headers=registered_user["headers"],
    ) as response:
        assert response.status_code == 200
        await response.aread()

    assert len(provider.calls) >= 2
    await _assert_recorded(registered_user["user_id"], response.headers["X-Request-ID"], provider)


async def test_a_turn_that_crosses_80_percent_carries_the_usage_warning(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The warning counts the turn's own tokens: the turn starts at 50% and ends past 80%."""

    first = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": "What is an FIR?"},
        headers=registered_user["headers"],
    )
    assert first.status_code == 200, first.text
    one_turn = provider.counted
    assert one_turn > 0
    await eventually(
        lambda: quota_used(registered_user["user_id"]), {"daily": one_turn, "weekly": one_turn}
    )
    # The day starts the second turn at 50% of this limit; the turn's own
    # remote calls (at least one more agent call) take it past 80%.
    _limit(monkeypatch, daily=2 * one_turn, weekly=None)

    second = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": "And again?"},
        headers=registered_user["headers"],
    )

    assert second.status_code == 200, second.text
    warning = second.json()["data"]["usage_warning"]
    # The turn-start read (the first turn) plus this turn's counted calls.
    assert (warning["quota_window"], warning["used"], warning["limit"]) == (
        "daily",
        provider.counted,
        2 * one_turn,
    ), provider.calls
    assert warning["used"] >= 0.8 * warning["limit"]


async def test_real_usage_exhausts_the_daily_quota_before_any_llm_call(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    provider: _Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    With the limit set to one turn's usage, the turn itself is allowed
    (the check runs before it), and the next request is refused before
    any LLM call.
    """

    first = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": "What is an FIR?"},
        headers=registered_user["headers"],
    )
    assert first.status_code == 200, first.text
    used = provider.counted
    assert used > 0
    await eventually(
        lambda: quota_used(registered_user["user_id"]), {"daily": used, "weekly": used}
    )
    _limit(monkeypatch, daily=used, weekly=None)
    calls_before = len(provider.calls)

    second = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": "And a second question?"},
        headers=registered_user["headers"],
    )

    assert second.status_code == 429, second.text
    error = second.json()["error"]
    assert error["code"] == ERROR_USAGE_LIMIT_REACHED
    assert (error["details"]["quota_window"], error["details"]["used"]) == ("daily", used)
    assert int(second.headers["Retry-After"]) >= 1
    assert len(provider.calls) == calls_before


async def _reset_audit(user_id: str) -> list[UserTokenQuotaReset]:
    async with session_factory() as session:
        result = await session.scalars(
            select(UserTokenQuotaReset).where(UserTokenQuotaReset.user_id == user_id)
        )
        return list(result.all())


@pytest_asyncio.fixture
async def admin(second_registered_user: dict) -> dict:
    async with session_factory() as session:
        await session.execute(
            update(User).where(User.id == second_registered_user["user_id"]).values(role="admin")
        )
        await session.commit()
    return second_registered_user


async def test_a_manual_reset_unlocks_the_user_and_keeps_the_history(
    e2e_client: AsyncClient,
    registered_user: dict,
    admin: dict,
    conversation_id: str,
    provider: _Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    POST /admin/usage/users/{id}/reset?quota_window=daily zeroes only the
    daily counter: the locked user chats again, the weekly counter and
    every llm_call_token_usage row stay, and the reset is audited with
    its actor.
    """

    user_id = registered_user["user_id"]
    chat = {"conversation_id": conversation_id, "message": "What is an FIR?"}
    first = await e2e_client.post("/api/v1/chat", data=chat, headers=registered_user["headers"])
    assert first.status_code == 200, first.text
    used = provider.counted
    await eventually(lambda: quota_used(user_id), {"daily": used, "weekly": used})
    calls = await eventually(lambda: call_count(user_id), len(provider.calls))
    _limit(monkeypatch, daily=used, weekly=None)
    locked = await e2e_client.post("/api/v1/chat", data=chat, headers=registered_user["headers"])
    assert locked.status_code == 429, locked.text

    try:
        reset = await e2e_client.post(
            f"/api/v1/admin/usage/users/{user_id}/reset",
            params={"quota_window": "daily"},
            headers=admin["headers"],
        )

        assert reset.status_code == 200, reset.text
        windows = reset.json()["data"]["windows"]
        assert [(w["quota_window"], w["tokens_cleared"]) for w in windows] == [("daily", used)]
        assert await quota_used(user_id) == {"daily": 0, "weekly": used}
        assert await call_count(user_id) == calls
        (audit,) = await _reset_audit(user_id)
        assert (audit.quota_window, audit.tokens_cleared, audit.reset_by) == (
            "daily",
            used,
            admin["user_id"],
        )

        unlocked = await e2e_client.post(
            "/api/v1/chat", data=chat, headers=registered_user["headers"]
        )
        assert unlocked.status_code == 200, unlocked.text
    finally:
        # Only this test's rows: its fresh user's resets, by id.
        ids = [row.id for row in await _reset_audit(user_id)]
        async with session_factory() as session:
            await session.execute(
                delete(UserTokenQuotaReset).where(UserTokenQuotaReset.id.in_(ids))
            )
            await session.commit()


async def test_resetting_an_unknown_user_is_404(e2e_client: AsyncClient, admin: dict) -> None:
    response = await e2e_client.post(
        "/api/v1/admin/usage/users/user_does-not-exist/reset",
        params={"quota_window": "both"},
        headers=admin["headers"],
    )

    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "USER_NOT_FOUND"
