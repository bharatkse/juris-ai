"""
Anthropic in the user's model settings (application/services/
user_llm_settings.py, JA-126): the provider off without its key, the
Claude models' picker info (context window, prices, the efforts each
takes), a pick's reasoning effort (stored, validated, applied to the turn
only while the pick runs, "Auto" = the model's default "low"), and the
cost-gated models (listed but not pickable, a stored pick falling back)
until LLM_COST_GATED_MODELS_ENABLED.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from application.services.system_settings import WriteRateLimiter
from application.services.user_llm_settings import (
    UserLLMSettingsService,
    UserRolePicks,
    UserRoleResolver,
)
from config.llm_providers import default_llm_providers
from config.model_catalog import default_model_catalog
from core.enums import LLMProviderEnum
from core.exceptions.credentials import LLMModelNotSelectableError
from core.exceptions.settings import SettingValidationError
from core.llm_models import CatalogModel, KeyStatusEnum, ModelCatalog, ModelStatusEnum
from core.llm_roles import LLMRoleConfig, RoleFallbackEnum, RoleSourceEnum
from core.request_context import bind_request_context
from core.runtime_config import RuntimeConfig
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.llm_turn_config import UserTurnConfig

LOCAL_ROLE = LLMRoleConfig(provider="local", model="qwen3:8b")
ANTHROPIC_KEY = {LLMProviderEnum.ANTHROPIC: "sk-ant-test-0000"}

SONNET = CatalogModel(
    id="lpm_sonnet", provider="anthropic", model="claude-sonnet-5-6", status=ModelStatusEnum.READY
)
HAIKU = CatalogModel(
    id="lpm_haiku", provider="anthropic", model="claude-haiku-5-5", status=ModelStatusEnum.READY
)
OPUS = CatalogModel(
    id="lpm_opus", provider="anthropic", model="claude-opus-5-6", status=ModelStatusEnum.READY
)
LOCAL = CatalogModel(
    id="lpm_local", provider="local", model="qwen3:8b", status=ModelStatusEnum.READY
)


class _Runtime:
    def current(self) -> RuntimeConfig:
        return RuntimeConfig(
            llm_routing=LOCAL_ROLE,
            llm_query=LOCAL_ROLE,
            local_model="qwen3:8b",
            llm_user_overrides_enabled=True,
        )

    async def snapshot(self) -> RuntimeConfig:
        return self.current()


@dataclass
class _Catalog:
    models: list[CatalogModel] = field(default_factory=lambda: [SONNET, HAIKU, OPUS, LOCAL])

    async def catalog(self) -> ModelCatalog:
        return ModelCatalog.of(self.models)


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def user(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    user_id = f"user_{uuid.uuid4().hex}"
    yield user_id
    async with factory() as session:
        await session.execute(
            delete(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id == user_id)
        )
        await session.commit()


def _resolver(*, keys: dict[LLMProviderEnum, str] | None, gated: bool) -> UserRoleResolver:
    return UserRoleResolver(
        keys=StaticCredentialStore(ANTHROPIC_KEY if keys is None else keys),
        catalog=_Catalog(),
        providers=default_llm_providers(),
        model_capabilities=default_model_catalog(),
        cost_gated_enabled=gated,
    )


def _service(
    session: AsyncSession, *, keys: dict[LLMProviderEnum, str] | None = None, gated: bool = False
) -> UserLLMSettingsService:
    return UserLLMSettingsService(
        session,
        runtime=_Runtime(),
        resolver=_resolver(keys=keys, gated=gated),
        picks=UserRolePicks(cache=None),
        limiter=WriteRateLimiter(limit=1000, window_seconds=60),
    )


async def _set(factory, user: str, model_id: str | None, effort: Any = None, **kw: Any) -> Any:
    async with factory() as session:
        return await _service(session, **kw).set_role(
            user_id=user, role="query", model_id=model_id, reasoning_effort=effort
        )


async def _turn(factory, user: str, *, gated: bool = False) -> RuntimeConfig:
    turn = UserTurnConfig(
        runtime=_Runtime(),  # type: ignore[arg-type]
        resolver=_resolver(keys=None, gated=gated),
        picks=UserRolePicks(cache=None),
        session_factory=factory,
    )
    with bind_request_context() as context:
        context.user_id = user
        return await turn()


async def test_without_its_key_anthropic_is_listed_off_with_no_models(factory, user) -> None:
    async with factory() as session:
        view = await _service(session, keys={}).settings(user)

    (anthropic,) = (p for p in view.providers if p.provider == "anthropic")
    assert (anthropic.label, anthropic.usable) == ("Anthropic", False)
    assert anthropic.unavailable_reason is KeyStatusEnum.NONE
    assert anthropic.key_entry is False
    assert view.models_by_provider["anthropic"] == ()


async def test_the_claude_models_carry_their_picker_info(factory, user) -> None:
    async with factory() as session:
        view = await _service(session).settings(user)

    models = {item.model.model: item for item in view.models_by_provider["anthropic"]}
    assert set(models) == {"claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5-6"}
    sonnet = models["claude-sonnet-5-6"]
    assert sonnet.selectable is True
    assert sonnet.info.context_window == 1_000_000
    assert (sonnet.info.input_price_per_mtok, sonnet.info.output_price_per_mtok) == (2.0, 10.0)
    assert sonnet.info.reasoning_efforts == ("low", "medium", "high", "xhigh", "max")
    assert sonnet.info.default_reasoning_effort == "low"
    # Opus is cost-gated: listed, not pickable while those are off.
    assert models["claude-opus-5-6"].selectable is False


async def test_a_pick_with_an_effort_runs_at_that_effort(factory, user) -> None:
    view = await _set(factory, user, SONNET.id, "high")

    assert view.answer.picked_reasoning_effort == "high"
    assert view.answer.effective.source is RoleSourceEnum.USER
    assert view.answer.effective.config.reasoning_effort == "high"
    config = await _turn(factory, user)
    assert (config.llm_query.provider, config.llm_query.model) == ("anthropic", SONNET.model)
    assert config.llm_query.reasoning_effort == "high"


async def test_auto_runs_at_the_models_default_low(factory, user) -> None:
    view = await _set(factory, user, HAIKU.id, None)

    assert view.answer.picked_reasoning_effort is None
    assert view.answer.effective.config.reasoning_effort == "low"


async def test_an_effort_the_model_doesnt_take_is_refused(factory, user) -> None:
    with pytest.raises(SettingValidationError):
        await _set(factory, user, LOCAL.id, "high")


async def test_following_the_default_drops_the_effort(factory, user) -> None:
    await _set(factory, user, SONNET.id, "max")
    view = await _set(factory, user, None, "max")
    assert view.answer.picked is None and view.answer.picked_reasoning_effort is None


async def test_a_cost_gated_model_cant_be_picked_while_off(factory, user) -> None:
    with pytest.raises(LLMModelNotSelectableError):
        await _set(factory, user, OPUS.id)

    view = await _set(factory, user, OPUS.id, "medium", gated=True)
    assert view.answer.effective.config.model == OPUS.model


async def test_a_stored_cost_gated_pick_falls_back_once_turned_off(factory, user) -> None:
    await _set(factory, user, OPUS.id, gated=True)

    async with factory() as session:
        view = await _service(session, gated=False).settings(user)
    assert view.answer.effective.source is RoleSourceEnum.GLOBAL
    assert view.answer.effective.fallback_reason is RoleFallbackEnum.MODEL_DISABLED
    assert view.answer.picked is not None and view.answer.picked.id == OPUS.id

    config = await _turn(factory, user, gated=False)
    assert config.llm_query.provider == "local"
