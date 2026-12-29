"""
RuntimeSettingsService (wiring/runtime_settings.py) and the admin
SystemSettingsService (application/services/system_settings.py), on the
unit-test SQLite database: TTL cache and invalidation, last-known-good when
the database can't be read, versioned writes, audit rows, locked keys,
secret masking, and the write rate limit.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.system_setting import SystemSetting, SystemSettingAudit
from adapters.persistence.sqlalchemy.models.user import User
from application.services.system_settings import SystemSettingsService, WriteRateLimiter
from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from config.runtime_settings import REGISTRY, spec_for
from core.enums import EnvironmentEnum
from core.exceptions.settings import (
    SettingLockedError,
    SettingValidationError,
    SettingVersionConflictError,
    SettingWriteRateLimitedError,
)
from core.quota import QuotaLimit
from wiring.runtime_settings import RuntimeSettingsService


def _settings(locked: str = "") -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        llm=LLMSettings(PLANNER_FAILOVER_PROVIDER="groq", LLM_LOCAL_BASE_URL="http://ollama:11434"),
        features=FeatureSettings(
            RAG_ENABLED=True,
            ROUTING_LLM_PROVIDER="default",
            LOCAL_ROUTING_FALLBACK_TO_REMOTE=False,
            RUNTIME_SETTINGS_LOCKED=locked,
        ),
    )


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    async with maker() as session:
        await session.execute(delete(SystemSettingAudit))
        await session.execute(delete(SystemSetting))
        await session.commit()


async def _service(factory, *, clock=None, locked: str = "") -> RuntimeSettingsService:
    service = RuntimeSettingsService(
        settings=_settings(locked),
        session_factory=factory,
        ttl_seconds=30,
        clock=clock or _Clock(),
    )
    await service.refresh()
    return service


async def _store(factory, key: str, value: object, version: int = 1) -> None:
    async with factory() as session:
        session.add(SystemSetting(key=key, value=value, value_type="bool", version=version))
        await session.commit()


# --- RuntimeSettingsService -----------------------------------------------------


@pytest.mark.asyncio
async def test_an_empty_table_is_the_bootstrap_configuration(factory) -> None:
    service = await _service(factory)

    assert service.current().rag_enabled is True
    assert service.current().routing_provider == "default"
    assert service.effective()["rag.enabled"].version == 0


@pytest.mark.asyncio
async def test_the_cache_is_served_until_the_ttl_then_re_read(factory) -> None:
    clock = _Clock()
    service = await _service(factory, clock=clock)
    await _store(factory, "rag.enabled", False)

    assert (await service.snapshot()).rag_enabled is True  # cached

    clock.now += 30
    assert (await service.snapshot()).rag_enabled is False
    assert service.effective()["rag.enabled"].source == "db"


@pytest.mark.asyncio
async def test_invalidate_forces_the_next_snapshot_to_re_read(factory) -> None:
    service = await _service(factory)
    await _store(factory, "rag.enabled", False)

    service.invalidate()

    assert (await service.snapshot()).rag_enabled is False


@pytest.mark.asyncio
async def test_a_database_outage_keeps_the_last_known_good_values(factory) -> None:
    service = await _service(factory)
    await _store(factory, "rag.enabled", False)
    await service.refresh()
    assert service.current().rag_enabled is False

    def broken():
        raise OSError("database down")

    service._session_factory = broken
    service.invalidate()
    with patch("wiring.runtime_settings.log") as log:
        config = await service.snapshot()

    assert config.rag_enabled is False
    log.warning.assert_called_once()
    assert "last-known-good" in log.warning.call_args.args[0]


@pytest.mark.asyncio
async def test_inconsistent_stored_rows_keep_the_previous_values(factory) -> None:
    service = await _service(factory)
    # Written around the API: fallback without local routing.
    await _store(factory, "routing.local_fallback_to_remote", True)

    with patch("wiring.runtime_settings.log") as log:
        await service.refresh()

    assert service.current().routing_local_fallback_to_remote is False
    log.error.assert_called_once()


@pytest.mark.asyncio
async def test_listeners_hear_about_a_changed_config(factory) -> None:
    service = await _service(factory)
    seen = []
    service.on_change(lambda old, new: seen.append((old.rag_enabled, new.rag_enabled)))
    await _store(factory, "rag.enabled", False)

    await service.refresh()
    await service.refresh()  # no change, no call

    assert seen == [(True, False)]


class _FakeConnection:
    def __init__(self, ready) -> None:
        self.listeners: dict[str, object] = {}
        self._ready = ready

    async def add_listener(self, channel: str, listener) -> None:
        self.listeners[channel] = listener
        if len(self.listeners) == 2:
            self._ready.set()

    def is_closed(self) -> bool:
        return False

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_notify_callbacks_listen_on_their_own_channel(factory, monkeypatch) -> None:
    import asyncio

    import asyncpg

    ready = asyncio.Event()
    connection = _FakeConnection(ready)

    async def connect(_dsn: str) -> _FakeConnection:
        return connection

    monkeypatch.setattr(asyncpg, "connect", connect)
    service = await _service(factory)
    service._listen_dsn = "postgresql://unused"
    heard: list[str | None] = []
    service.on_notify("llm_credentials_changed", heard.append)

    task = asyncio.create_task(service._listen())
    await asyncio.wait_for(ready.wait(), timeout=2)
    await asyncio.sleep(0)
    connection.listeners["llm_credentials_changed"](None, 1, "llm_credentials_changed", "xai")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert set(connection.listeners) == {"system_settings_changed", "llm_credentials_changed"}
    # None after (re)connecting: anything may have changed while it was down.
    assert heard == [None, "xai"]


class _DroppingConnection(_FakeConnection):
    """Subscribes, then reports itself closed: the listener must reconnect."""

    def is_closed(self) -> bool:
        return len(self.listeners) == 2


@pytest.mark.asyncio
async def test_a_reconnect_resubscribes_every_channel_and_drops_both_caches(
    factory, monkeypatch
) -> None:
    import asyncio

    import asyncpg

    from wiring import runtime_settings as runtime_settings_module

    ready = asyncio.Event()
    first, second = _DroppingConnection(asyncio.Event()), _FakeConnection(ready)
    connections = [first, second]

    async def connect(_dsn: str) -> _FakeConnection:
        return connections.pop(0)

    monkeypatch.setattr(asyncpg, "connect", connect)
    monkeypatch.setattr(runtime_settings_module, "_LISTEN_RETRY_SECONDS", 0)
    service = await _service(factory)
    service._listen_dsn = "postgresql://unused"
    settings_drops: list[None] = []
    real_invalidate = service.invalidate

    def invalidate() -> None:
        settings_drops.append(None)
        real_invalidate()

    monkeypatch.setattr(service, "invalidate", invalidate)
    credential_drops: list[str | None] = []
    service.on_notify("llm_credentials_changed", credential_drops.append)

    task = asyncio.create_task(service._listen())
    await asyncio.wait_for(ready.wait(), timeout=2)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    channels = {"system_settings_changed", "llm_credentials_changed"}
    assert set(first.listeners) == channels
    assert set(second.listeners) == channels
    # Each connect drops both caches: NOTIFYs sent while it was down are lost.
    assert len(settings_drops) == 2
    assert credential_drops == [None, None]
    # The new connection's listeners still reach the callbacks.
    second.listeners["llm_credentials_changed"](None, 1, "llm_credentials_changed", "groq")
    assert credential_drops == [None, None, "groq"]


@pytest.mark.asyncio
async def test_notify_callbacks_are_registered_before_start(factory) -> None:
    service = await _service(factory)
    service._listen_task = object()  # started

    with pytest.raises(RuntimeError, match="before start"):
        service.on_notify("llm_credentials_changed", lambda _payload: None)


# --- SystemSettingsService (admin writes) --------------------------------------------


async def _admin(factory, runtime, limiter=None) -> tuple[SystemSettingsService, AsyncSession]:
    session = factory()
    return (
        SystemSettingsService(
            session,
            runtime=runtime,
            limiter=limiter or WriteRateLimiter(limit=100, window_seconds=60),
        ),
        session,
    )


async def _audit(factory) -> list[SystemSettingAudit]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(SystemSettingAudit).order_by(SystemSettingAudit.changed_at)
                )
            ).scalars()
        )


@pytest.mark.asyncio
async def test_a_write_stores_audits_and_applies_at_once(factory) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)

    view = await admin.update(
        key="rag.enabled", value=False, expected_version=0, user_id="usr_a", request_id="req-1"
    )
    await session.close()

    assert (view.value, view.source, view.version) == (False, "db", 1)
    assert runtime.current().rag_enabled is False
    [audit] = await _audit(factory)
    assert (audit.key, audit.old_value, audit.new_value, audit.changed_by, audit.request_id) == (
        "rag.enabled",
        None,
        False,
        "usr_a",
        "req-1",
    )


@pytest.mark.asyncio
async def test_a_stale_version_is_a_conflict_and_changes_nothing(factory) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)
    await admin.update(
        key="rag.enabled", value=False, expected_version=0, user_id="usr_a", request_id=None
    )

    with pytest.raises(SettingVersionConflictError) as raised:
        await admin.update(
            key="rag.enabled", value=True, expected_version=0, user_id="usr_b", request_id=None
        )
    await session.close()

    assert raised.value.status_code == 409
    assert raised.value.error_code == "SETTINGS_VERSION_CONFLICT"
    assert runtime.current().rag_enabled is False
    assert len(await _audit(factory)) == 1


@pytest.mark.asyncio
async def test_an_invalid_combination_is_422_and_stores_nothing(factory) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)

    with pytest.raises(SettingValidationError, match="routing.provider=local"):
        await admin.update(
            key="routing.local_fallback_to_remote",
            value=True,
            expected_version=0,
            user_id="u",
            request_id=None,
        )
    await session.close()

    assert runtime.effective()["routing.local_fallback_to_remote"].source != "db"
    assert await _audit(factory) == []


@pytest.mark.asyncio
async def test_a_locked_key_can_not_be_written_or_reset(factory) -> None:
    runtime = await _service(factory, locked="rag.enabled")
    admin, session = await _admin(factory, runtime)

    with pytest.raises(SettingLockedError):
        await admin.update(
            key="rag.enabled", value=False, expected_version=0, user_id="u", request_id=None
        )
    with pytest.raises(SettingLockedError):
        await admin.reset(key="rag.enabled", expected_version=0, user_id="u", request_id=None)
    await session.close()

    assert runtime.effective()["rag.enabled"].locked is True


@pytest.mark.asyncio
async def test_a_reset_returns_to_the_bootstrap_value_and_is_audited(factory) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)
    await admin.update(
        key="planner.timeout_s", value=90, expected_version=0, user_id="u", request_id=None
    )

    view = await admin.reset(
        key="planner.timeout_s", expected_version=1, user_id="u", request_id="req-2"
    )
    await session.close()

    assert view.source != "db"
    assert view.value == runtime.settings.llm.PLANNER_TIMEOUT_S
    reset = (await _audit(factory))[-1]
    assert (reset.old_value, reset.new_value, reset.request_id) == (90.0, None, "req-2")


@pytest.mark.asyncio
async def test_secret_values_are_masked_in_views_and_audit_rows(factory, monkeypatch) -> None:
    monkeypatch.setitem(
        REGISTRY, "llm.local.model", replace(REGISTRY["llm.local.model"], is_secret=True)
    )
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)

    view = await admin.update(
        key="llm.local.model", value="qwen3:4b", expected_version=0, user_id="u", request_id=None
    )
    await session.close()

    assert view.value == "********"
    [audit] = await _audit(factory)
    assert audit.new_value == "********"
    assert runtime.current().local_model == "qwen3:4b"  # the real value is used


def test_the_write_rate_limit() -> None:
    limiter = WriteRateLimiter(limit=2, window_seconds=60)
    limiter.check("u", now=0)
    limiter.check("u", now=1)

    with pytest.raises(SettingWriteRateLimitedError) as raised:
        limiter.check("u", now=2)

    assert raised.value.status_code == 429
    limiter.check("other", now=2)
    limiter.check("u", now=61)


# --- quota.limits / quota.user_overrides ----------------------------------------

QUOTA_LIMITS = {
    "member": {"daily_tokens": 1_000, "weekly_tokens": 5_000},
    "admin": {"daily_tokens": None, "weekly_tokens": None},
}


async def _quota_user(factory) -> str:
    user = User(email=f"quota-{uuid.uuid4().hex}@example.com", password_hash="x")
    async with factory() as session:
        session.add(user)
        await session.commit()
    return user.id


@pytest.mark.asyncio
async def test_quota_limits_and_overrides_are_written_together_and_audited(factory) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)
    user_id = await _quota_user(factory)

    limits, overrides = await admin.update_quota(
        limits=QUOTA_LIMITS,
        limits_version=0,
        user_overrides={user_id: {"weekly_tokens": None}},
        user_overrides_version=0,
        user_id="usr_a",
        request_id="req-q",
    )
    await session.close()

    assert (limits.version, overrides.version) == (1, 1)
    config = runtime.current()
    assert config.quota_limits["member"] == QuotaLimit(daily_tokens=1_000, weekly_tokens=5_000)
    assert config.quota_limits["admin"] == QuotaLimit()
    assert config.quota_user_overrides == {user_id: {"weekly_tokens": None}}
    assert sorted(audit.key for audit in await _audit(factory)) == [
        "quota.limits",
        "quota.user_overrides",
    ]


@pytest.mark.asyncio
async def test_a_stale_overrides_version_writes_neither_key(factory) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)

    with pytest.raises(SettingVersionConflictError):
        await admin.update_quota(
            limits=QUOTA_LIMITS,
            limits_version=0,
            user_overrides={},
            user_overrides_version=7,
            user_id="usr_a",
            request_id=None,
        )
    await session.close()

    assert runtime.effective()["quota.limits"].source != "db"
    assert await _audit(factory) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("via", ["put", "patch"])
async def test_an_override_for_an_unknown_user_is_422(factory, via: str) -> None:
    runtime = await _service(factory)
    admin, session = await _admin(factory, runtime)
    overrides = {"user_missing": {"daily_tokens": 10}}

    with pytest.raises(SettingValidationError, match="unknown user"):
        if via == "put":
            await admin.update_quota(
                limits=QUOTA_LIMITS,
                limits_version=0,
                user_overrides=overrides,
                user_overrides_version=0,
                user_id="usr_a",
                request_id=None,
            )
        else:
            await admin.update(
                key="quota.user_overrides",
                value=overrides,
                expected_version=0,
                user_id="usr_a",
                request_id=None,
            )
    await session.close()

    assert await _audit(factory) == []


@pytest.mark.parametrize(
    "value",
    [
        {"reader": {"daily_tokens": 1, "weekly_tokens": 1}},
        {"member": {"daily_tokens": 10, "weekly_tokens": 5}},
        {"member": {"daily_tokens": 0, "weekly_tokens": 5}},
        {"member": {"daily_tokens": 1}},
        {"member": {"daily_tokens": True, "weekly_tokens": 5}},
    ],
    ids=["no-member", "weekly-below-daily", "zero", "missing-window", "bool"],
)
def test_invalid_quota_limits_are_refused(value: object) -> None:
    with pytest.raises(SettingValidationError):
        spec_for("quota.limits").validate(value)


@pytest.mark.parametrize(
    "value",
    [{"u": {}}, {"u": {"monthly_tokens": 1}}, {"u": {"daily_tokens": -1}}, {"u": 5}],
    ids=["empty", "unknown-window", "negative", "not-a-mapping"],
)
def test_invalid_quota_overrides_are_refused(value: object) -> None:
    with pytest.raises(SettingValidationError):
        spec_for("quota.user_overrides").validate(value)
