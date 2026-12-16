"""
LLMModelSyncService (application/services/llm_model_sync.py) on its own
in-memory SQLite database, with a fake provider list and checker: the
listing applied (new needs_check, excluded patterns dropped, unlisted
retired, relisted rechecked), a failed sync leaving the models alone and
recording why, checks one at a time at the global pace, a run another
worker holds skipped, and background runs carrying no user (their calls are
recorded as internal and count toward no one's quota).

The advisory lock itself (two workers, one runs) needs Postgres:
tests/e2e/test_llm_model_sync_lock.py.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from adapters.clients.llm.base import _record_call
from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from adapters.persistence.sqlalchemy.models.llm_provider_sync_state import LLMProviderSyncState
from application.services.llm_model_sync import LLMModelSyncService, RunOutcomeEnum
from config.llm_providers import default_llm_providers
from core.credentials import KeyUse
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientAuthenticationError, ClientRateLimitError
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import ListedModel, ModelNotListedError
from core.quota import counts_toward_quota
from core.request_context import bind_request_context, current_request_context
from core.token_usage import LLMCallTokenUsageDTO, install_token_usage_sink
from tests.builders.adapters.clients.llm import build_llm_request

START = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
EXCLUDE = ("whisper", "guard")


@pytest_asyncio.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    tables = [LLMProviderModel.__table__, LLMProviderSyncState.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@dataclass
class _Clock:
    now: datetime = START
    slept: list[float] = field(default_factory=list)

    def __call__(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)


@dataclass
class _Provider:
    """Lister and checker: the listing (or the error it raises) and per-model outcomes."""

    listing: list[ListedModel] | BaseException = field(default_factory=list)
    outcomes: dict[str, BaseException] = field(default_factory=dict)
    checked: list[str] = field(default_factory=list)
    contexts: list[object] = field(default_factory=list)
    clock: _Clock | None = None

    async def list_models(self, provider: LLMProviderEnum) -> list[ListedModel]:
        if isinstance(self.listing, BaseException):
            raise self.listing
        return list(self.listing)

    async def check(self, provider: LLMProviderEnum, model: str) -> None:
        self.checked.append(model)
        self.contexts.append(current_request_context())
        if self.clock is not None:
            self.clock.now += timedelta(seconds=1)
        # One structured call, recorded as a real client would.
        _record_call(
            request=build_llm_request(),
            provider=provider.value,
            model=model,
            usage=None,
            status="ok",
            started=time.perf_counter(),
            key_use=KeyUse(),
        )
        if model in self.outcomes:
            raise self.outcomes[model]


@dataclass
class _Lock:
    held: bool = True
    names: list[str] = field(default_factory=list)

    @asynccontextmanager
    async def hold(self, name: str) -> AsyncIterator[bool]:
        self.names.append(name)
        yield self.held


def _service(
    factory,
    provider: _Provider,
    *,
    lock: _Lock | None = None,
    clock: _Clock | None = None,
    changed: list[str] | None = None,
    checks_per_minute: int = 5,
) -> LLMModelSyncService:
    clock = clock or _Clock()
    provider.clock = clock
    return LLMModelSyncService(
        session_factory=factory,
        lister=provider,
        checker=provider,
        lock=lock or _Lock(),
        providers=default_llm_providers(),
        exclude_patterns=EXCLUDE,
        on_changed=(changed if changed is not None else []).append,
        checks_per_minute=checks_per_minute,
        sleep=clock.sleep,
        now=clock,
    )


async def _rows(factory) -> dict[str, LLMProviderModel]:
    async with factory() as session:
        rows = (await session.execute(select(LLMProviderModel))).scalars().all()
    return {row.model: row for row in rows}


async def _state(factory, provider: str) -> LLMProviderSyncState | None:
    async with factory() as session:
        return await session.get(LLMProviderSyncState, provider)


def _listed(*names: str) -> list[ListedModel]:
    return [ListedModel(model=name, created_at=START) for name in names]


# -- the listing ---------------------------------------------------------------------------


async def test_a_sync_adds_chat_models_and_checks_them(factory) -> None:
    provider = _Provider(
        listing=_listed("openai/gpt-oss-120b", "whisper-large-v3", "llama-guard-4", "bad/model"),
        outcomes={"bad/model": ModelNotListedError()},
    )
    changed: list[str] = []
    result = await _service(factory, provider, changed=changed).run("groq")

    assert (result.outcome, result.added, result.retired) == (RunOutcomeEnum.SYNCED, 2, 0)
    rows = await _rows(factory)
    assert set(rows) == {"openai/gpt-oss-120b", "bad/model"}
    assert rows["openai/gpt-oss-120b"].status == "ready"
    assert rows["openai/gpt-oss-120b"].provider_created_at.replace(tzinfo=UTC) == START
    assert (rows["bad/model"].status, rows["bad/model"].status_detail) == (
        "failed",
        "model_not_found",
    )
    # Seen together: checked one at a time, in no set order.
    assert sorted(provider.checked) == ["bad/model", "openai/gpt-oss-120b"]
    state = await _state(factory, "groq")
    assert state is not None and state.last_sync_error is None
    # Every write drops this worker's catalog (and notifies the others).
    assert set(changed) == {"groq"}


async def test_an_unlisted_model_is_retired_and_a_relisted_one_rechecked(factory) -> None:
    provider = _Provider(listing=_listed("a", "b"))
    service = _service(factory, provider)
    await service.run("groq")

    provider.listing = _listed("a")
    result = await service.run("groq")
    assert (result.added, result.retired) == (0, 1)
    rows = await _rows(factory)
    assert (rows["a"].status, rows["b"].status) == ("ready", "retired")

    provider.listing = _listed("a", "b")
    provider.checked.clear()
    await service.run("groq")
    assert (await _rows(factory))["b"].status == "ready"
    assert provider.checked == ["b"]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ClientAuthenticationError(message="no"), "auth_failed"),
        (ClientRateLimitError(message="slow down"), "rate_limited"),
        (LLMCredentialMissingError(provider="groq"), "auth_failed"),
        (TimeoutError(), "timeout"),
    ],
)
async def test_a_failed_sync_changes_no_model_and_records_why(
    factory, error: BaseException, code: str
) -> None:
    provider = _Provider(listing=_listed("a"))
    service = _service(factory, provider)
    await service.run("groq")

    provider.listing = error
    result = await service.run("groq")

    assert (result.outcome, result.error.value) == (RunOutcomeEnum.SYNC_FAILED, code)
    assert (await _rows(factory))["a"].status == "ready"
    state = await _state(factory, "groq")
    assert state is not None and state.last_sync_error == code
    assert state.last_synced_at is not None


async def test_a_failed_check_is_a_code_never_provider_text(factory) -> None:
    provider = _Provider(
        listing=_listed("a"),
        outcomes={"a": ClientRateLimitError(message="key gsk_secret rate limited")},
    )
    await _service(factory, provider).run("groq")

    row = (await _rows(factory))["a"]
    assert (row.status, row.status_detail) == ("failed", "rate_limited")


# -- pacing, queue and lock -------------------------------------------------------------


async def test_checks_run_one_at_a_time_at_the_global_pace(factory) -> None:
    clock = _Clock()
    provider = _Provider(listing=_listed("a", "b", "c"))
    await _service(factory, provider, clock=clock, checks_per_minute=2).run("groq")

    assert sorted(provider.checked) == ["a", "b", "c"]
    # Two checks in the minute: the third waits until the first is a minute old.
    assert clock.slept == [pytest.approx(59.0)]
    assert all(row.status == "ready" for row in (await _rows(factory)).values())


async def test_a_run_without_sync_checks_what_was_left_unchecked(factory) -> None:
    # A worker stopped mid-check: its needs_check rows are the queue.
    async with factory() as session:
        session.add(LLMProviderModel(provider="groq", model="left", status="needs_check"))
        await session.commit()
    provider = _Provider(listing=ClientAuthenticationError(message="unused"))

    result = await _service(factory, provider).run("groq", sync=False)

    assert result.outcome is RunOutcomeEnum.SKIPPED
    assert provider.checked == ["left"]
    assert (await _rows(factory))["left"].status == "ready"
    assert await _state(factory, "groq") is None


async def test_a_run_another_worker_holds_is_skipped(factory) -> None:
    provider = _Provider(listing=_listed("a"))
    lock = _Lock(held=False)
    result = await _service(factory, provider, lock=lock).run("xai")

    assert result.outcome is RunOutcomeEnum.SKIPPED
    assert lock.names == ["xai"]
    assert await _rows(factory) == {}
    assert provider.checked == []


async def test_refresh_returns_after_the_sync_and_checks_after(factory) -> None:
    release = asyncio.Event()
    provider = _Provider(listing=_listed("a"))
    original = provider.check

    async def slow_check(name: LLMProviderEnum, model: str) -> None:
        await release.wait()
        await original(name, model)

    provider.check = slow_check  # type: ignore[method-assign]
    service = _service(factory, provider)

    result = await asyncio.wait_for(service.refresh("groq"), timeout=5)
    assert (result.outcome, result.added) == (RunOutcomeEnum.SYNCED, 1)
    assert (await _rows(factory))["a"].status == "needs_check"

    release.set()
    for _ in range(100):
        if (await _rows(factory))["a"].status == "ready":
            break
        await asyncio.sleep(0.01)
    assert (await _rows(factory))["a"].status == "ready"
    await service.aclose()


# -- no user ------------------------------------------------------------------------------


async def test_background_runs_carry_no_user_and_count_toward_no_quota(factory) -> None:
    recorded: list[LLMCallTokenUsageDTO] = []
    install_token_usage_sink(recorded.append)
    try:
        provider = _Provider(listing=_listed("a"))
        service = _service(factory, provider)
        # Started from an admin's request: the run still belongs to no one.
        with bind_request_context() as context:
            context.user_id = "usr_admin"
            service.start("groq")
        for _ in range(100):
            if provider.checked:
                break
            await asyncio.sleep(0.01)
        await asyncio.gather(*service._tasks)
    finally:
        install_token_usage_sink(None)

    assert provider.contexts == [None]
    (call,) = recorded
    assert (call.user_id, call.role, call.request_id) == (None, "internal", None)
    assert counts_toward_quota(provider=call.provider, user_id=call.user_id) is False
