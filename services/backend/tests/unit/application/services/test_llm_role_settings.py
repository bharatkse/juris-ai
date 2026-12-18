"""
The global LLM models service (application/services/llm_models.py) over
the unit database: the global role defaults (a ready model, "latest" for a
hosted provider, the local default model; refused: "latest" for local, a
model that isn't ready, a provider with no key), and the provider view
(models with status and "latest"), "Refresh models" and "Re-check".
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.llm_model_catalog import ModelCatalogCache
from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from adapters.persistence.sqlalchemy.models.system_setting import SystemSetting, SystemSettingAudit
from application.services.llm_credentials import ProviderView
from application.services.llm_model_sync import RunOutcomeEnum, SyncResult
from application.services.llm_models import LLMModelsService
from application.services.system_settings import (
    LLM_QUERY_KEY,
    LLM_ROUTING_KEY,
    SystemSettingsService,
    WriteRateLimiter,
)
from application.services.user_llm_settings import UserRoleResolver
from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from config.llm_providers import LLMProviderInfo
from config.model_catalog import default_model_catalog
from core.enums import EnvironmentEnum, LLMProviderEnum
from core.exceptions.credentials import (
    LLMModelNotFoundError,
    LLMModelNotSelectableError,
    LLMProviderInvalidError,
)
from core.exceptions.settings import SettingValidationError
from core.llm_models import LATEST_MODEL
from core.llm_roles import RoleFallbackEnum, RoleSourceEnum
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.runtime_settings import RuntimeSettingsService

GROQ_KEY = {LLMProviderEnum.GROQ: "gsk_test-key-0001"}


@dataclass
class _Sync:
    refreshed: list[str] = field(default_factory=list)
    started: list[tuple[str, bool]] = field(default_factory=list)

    async def refresh(self, provider: str) -> SyncResult:
        self.refreshed.append(provider)
        return SyncResult(outcome=RunOutcomeEnum.SYNCED)

    def start(self, provider: str, *, sync: bool = True) -> None:
        self.started.append((provider, sync))


@dataclass
class _Credentials:
    """The provider list LLMModelsService reads (keys aren't under test here)."""

    providers_: dict[str, LLMProviderInfo]

    async def providers(self) -> list[ProviderView]:
        return [
            ProviderView(provider=name, info=info, key=None)
            for name, info in self.providers_.items()
        ]


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    async with maker() as session:
        keys = (LLM_ROUTING_KEY, LLM_QUERY_KEY)
        await session.execute(delete(SystemSettingAudit).where(SystemSettingAudit.key.in_(keys)))
        await session.execute(delete(SystemSetting).where(SystemSetting.key.in_(keys)))
        await session.commit()


@pytest_asyncio.fixture
async def models(factory) -> AsyncIterator[dict[str, LLMProviderModel]]:
    """This test's own groq models (a unique prefix); cleanup deletes only them."""

    tag = uuid.uuid4().hex[:8]
    rows = {
        "old": LLMProviderModel(
            provider="groq",
            model=f"t{tag}/old",
            status="ready",
            provider_created_at=datetime(2026, 1, 1, tzinfo=UTC),
        ),
        "new": LLMProviderModel(
            provider="groq",
            model=f"t{tag}/new",
            status="ready",
            provider_created_at=datetime(2099, 1, 1, tzinfo=UTC),
        ),
        "unchecked": LLMProviderModel(
            provider="groq", model=f"t{tag}/unchecked", status="needs_check"
        ),
        "retired": LLMProviderModel(provider="groq", model=f"t{tag}/retired", status="retired"),
    }
    async with factory() as session:
        session.add_all(rows.values())
        await session.commit()
    yield rows
    async with factory() as session:
        ids = [row.id for row in rows.values()]
        await session.execute(delete(LLMProviderModel).where(LLMProviderModel.id.in_(ids)))
        await session.commit()


async def _service(
    factory, keys: dict[LLMProviderEnum, str], sync: _Sync | None = None
) -> LLMModelsService:
    settings = Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        llm=LLMSettings(LLM_LOCAL_BASE_URL="http://o:11434"),
        features=FeatureSettings(RAG_ENABLED=True, ROUTING_LLM_PROVIDER="default"),
    )
    runtime = RuntimeSettingsService(settings=settings, session_factory=factory, ttl_seconds=30)
    await runtime.refresh()
    store = StaticCredentialStore(keys)
    session = factory()
    limiter = WriteRateLimiter(limit=100, window_seconds=60)
    providers = settings.llm.LLM_PROVIDERS
    credentials: Any = _Credentials(providers)
    return LLMModelsService(
        session,
        credentials=credentials,
        sync=sync or _Sync(),
        settings=SystemSettingsService(
            session, runtime=runtime, credentials=store, limiter=limiter
        ),
        resolver=UserRoleResolver(
            keys=store,
            catalog=ModelCatalogCache(session_factory=factory, ttl_s=0),
            providers=providers,
            model_capabilities=default_model_catalog(),
        ),
        runtime=runtime,
        providers=providers,
        limiter=limiter,
    )


async def _set(service: LLMModelsService, role: str, provider: str, model: str) -> Any:
    try:
        return await service.set_default(
            role=role, provider=provider, model=model, user_id="usr_a", request_id=None
        )
    finally:
        await service.session.close()


async def test_both_defaults_start_on_the_local_model(factory) -> None:
    service = await _service(factory, {})
    view = await service.defaults()
    await service.session.close()

    for default in (view.routing, view.query):
        assert (default.setting.value["provider"], default.setting.value["model"]) == (
            "local",
            "qwen3:8b",
        )
        assert default.setting.version == 0
        assert default.effective.source is RoleSourceEnum.GLOBAL
        assert default.effective.fallback_reason is None


async def test_a_ready_model_becomes_the_default(factory, models) -> None:
    service = await _service(factory, GROQ_KEY)
    view = await _set(service, "query", "groq", models["old"].model)

    assert view.query.setting.version == 1
    assert view.query.effective.model_id == models["old"].id
    assert view.routing.setting.value["provider"] == "local"


async def test_latest_resolves_to_the_newest_ready_model(factory, models) -> None:
    service = await _service(factory, GROQ_KEY)
    view = await _set(service, "routing", "groq", LATEST_MODEL)

    assert view.routing.setting.value["model"] == LATEST_MODEL
    assert view.routing.effective.model_id == models["new"].id


async def test_the_configured_local_model_is_always_allowed(factory) -> None:
    service = await _service(factory, {})
    view = await _set(service, "query", "local", "qwen3:8b")
    assert view.query.setting.version == 1


@pytest.mark.parametrize(
    ("provider", "model", "error"),
    [
        ("local", LATEST_MODEL, SettingValidationError),
        ("groq", "unchecked", LLMModelNotSelectableError),
        ("groq", "retired", LLMModelNotSelectableError),
        ("groq", "not/listed", LLMModelNotSelectableError),
        ("nope", "x", LLMProviderInvalidError),
    ],
)
async def test_a_default_that_cant_be_used_is_refused(
    factory, models, provider: str, model: str, error: type[Exception]
) -> None:
    name = models[model].model if model in models else model
    service = await _service(factory, GROQ_KEY)
    with pytest.raises(error):
        await _set(service, "query", provider, name)


async def test_a_default_on_a_provider_with_no_key_is_refused(factory, models) -> None:
    service = await _service(factory, {})
    with pytest.raises(SettingValidationError) as exc:
        await _set(service, "query", "groq", LATEST_MODEL)
    assert "has no API key" in exc.value.message


async def test_an_unknown_role_is_refused(factory) -> None:
    service = await _service(factory, {})
    with pytest.raises(SettingValidationError):
        await _set(service, "planner", "local", "qwen3:8b")


async def test_a_default_whose_key_is_removed_falls_back_to_local(factory, models) -> None:
    service = await _service(factory, GROQ_KEY)
    await _set(service, "query", "groq", LATEST_MODEL)

    service = await _service(factory, {})
    view = await service.defaults()
    await service.session.close()
    effective = view.query.effective
    assert (effective.source, effective.fallback_reason, effective.config.provider) == (
        RoleSourceEnum.FALLBACK,
        RoleFallbackEnum.NO_KEY,
        "local",
    )


async def test_refresh_syncs_now_and_recheck_queues_a_model(factory, models) -> None:
    sync = _Sync()
    service = await _service(factory, GROQ_KEY, sync)
    await service.refresh_models(provider="groq", user_id="usr_a")
    view = await service.recheck(model_id=models["old"].id, user_id="usr_a")
    await service.session.close()

    assert sync.refreshed == ["groq"]
    assert sync.started == [("groq", False)]
    by_id = {item.model.id: item for item in view.models}
    assert by_id[models["old"].id].model.status.value == "needs_check"
    assert by_id[models["new"].id].is_latest is True


async def test_a_retired_or_unknown_model_cant_be_rechecked(factory, models) -> None:
    service = await _service(factory, GROQ_KEY)
    for model_id in (models["retired"].id, "lpm_missing"):
        with pytest.raises(LLMModelNotFoundError):
            await service.recheck(model_id=model_id, user_id="usr_a")
    await service.session.close()
