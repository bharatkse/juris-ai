"""
SystemSettingsService's LLM roles (GET/PUT /admin/settings/llm): the
providers and models a role may use, both roles written together, and the
rule that a role only moves to a provider with an API key.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.system_setting import SystemSetting, SystemSettingAudit
from application.services.system_settings import (
    LLM_QUERY_KEY,
    LLM_ROUTING_KEY,
    SettingChange,
    SystemSettingsService,
    WriteRateLimiter,
)
from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from core.enums import EnvironmentEnum, LLMProviderEnum
from core.exceptions.settings import SettingValidationError
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.runtime_settings import RuntimeSettingsService


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    async with maker() as session:
        await session.execute(
            delete(SystemSettingAudit).where(
                SystemSettingAudit.key.in_((LLM_ROUTING_KEY, LLM_QUERY_KEY))
            )
        )
        await session.execute(
            delete(SystemSetting).where(SystemSetting.key.in_((LLM_ROUTING_KEY, LLM_QUERY_KEY)))
        )
        await session.commit()


async def _admin(
    factory, keys: dict[LLMProviderEnum, str]
) -> tuple[SystemSettingsService, RuntimeSettingsService]:
    runtime = RuntimeSettingsService(
        settings=Settings(
            app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
            llm=LLMSettings(PLANNER_FAILOVER_PROVIDER="groq", LLM_LOCAL_BASE_URL="http://o:11434"),
            features=FeatureSettings(RAG_ENABLED=True, ROUTING_LLM_PROVIDER="default"),
        ),
        session_factory=factory,
        ttl_seconds=30,
    )
    await runtime.refresh()
    service = SystemSettingsService(
        factory(),
        runtime=runtime,
        credentials=StaticCredentialStore(keys),
        limiter=WriteRateLimiter(limit=100, window_seconds=60),
    )
    return service, runtime


def _role(provider: str, model: str, **extra: object) -> dict[str, object]:
    return {"provider": provider, "model": model, **extra}


@pytest.mark.asyncio
async def test_the_view_lists_each_provider_with_its_key_state_and_usable_models(
    factory,
) -> None:
    service, _ = await _admin(factory, {LLMProviderEnum.GROQ: "gsk_test-key-0001"})
    view = await service.llm()
    await service.session.close()

    by_provider = {p.provider: p for p in view.providers}
    assert by_provider["local"].configured is True
    assert by_provider["groq"].configured is True
    assert by_provider["xai"].configured is False
    grok = {m.id: m for m in by_provider["xai"].models}["grok-4.7"]
    assert (grok.reasoning, grok.supports_reasoning_effort) == (True, True)
    assert view.routing.key == LLM_ROUTING_KEY
    assert view.query.value["provider"] == "groq"


@pytest.mark.asyncio
async def test_a_role_cannot_move_to_a_provider_with_no_key(factory) -> None:
    service, runtime = await _admin(factory, {LLMProviderEnum.GROQ: "gsk_test-key-0001"})
    with pytest.raises(SettingValidationError) as exc:
        await service.update_llm(
            changes={LLM_QUERY_KEY: SettingChange(_role("xai", "grok-4.7"), 0)},
            user_id="usr_a",
            request_id=None,
        )
    await service.session.close()

    assert exc.value.key == LLM_QUERY_KEY
    assert "has no API key" in exc.value.message
    assert runtime.current().llm_query.provider == "groq"


@pytest.mark.asyncio
async def test_both_roles_are_written_together(factory) -> None:
    service, runtime = await _admin(
        factory, {LLMProviderEnum.GROQ: "gsk_test-key-0001", LLMProviderEnum.XAI: "xai-key-0002"}
    )
    view = await service.update_llm(
        changes={
            LLM_ROUTING_KEY: SettingChange(_role("xai", "grok-4.7"), 0),
            LLM_QUERY_KEY: SettingChange(_role("xai", "grok-4.7", reasoning_effort="low"), 0),
        },
        user_id="usr_a",
        request_id=None,
    )
    await service.session.close()

    assert (view.routing.version, view.query.version) == (1, 1)
    assert runtime.current().llm_routing.provider == "xai"
    assert runtime.current().llm_query.reasoning_effort == "low"


@pytest.mark.asyncio
async def test_a_role_on_a_provider_that_lost_its_key_can_still_be_tuned(factory) -> None:
    keys = {LLMProviderEnum.GROQ: "gsk_test-key-0001"}
    service, runtime = await _admin(factory, keys)
    keys.clear()  # The groq key is gone; the query role stays on groq.
    service._credentials = StaticCredentialStore(keys)

    view = await service.update_llm(
        changes={
            LLM_QUERY_KEY: SettingChange(
                _role("groq", runtime.current().llm_query.model, temperature=0.1), 0
            )
        },
        user_id="usr_a",
        request_id=None,
    )
    await service.session.close()
    assert view.query.value["temperature"] == 0.1


@pytest.mark.asyncio
async def test_an_empty_change_is_refused(factory) -> None:
    service, _ = await _admin(factory, {})
    with pytest.raises(SettingValidationError):
        await service.update_llm(changes={}, user_id="usr_a", request_id=None)
    await service.session.close()
