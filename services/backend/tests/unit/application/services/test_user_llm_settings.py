"""
A user's own LLM settings (application/services/user_llm_settings.py) and
what their turns run with (wiring/llm_turn_config.py), over the unit
database: role precedence (user, then global, then env), the flags (off:
user rows ignored, not deleted), fallbacks that never fail a turn (no key,
model no longer allowed), and the own-key routes.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from application.services.system_settings import WriteRateLimiter
from application.services.user_llm_settings import UserLLMSettingsService, UserRoleResolver
from config.model_catalog import ModelCapabilities
from core.credentials import UserKeyStatus
from core.enums import LLMProviderEnum
from core.exceptions.settings import (
    LLMUserSettingsDisabledError,
    SettingValidationError,
    SettingVersionConflictError,
)
from core.llm_roles import LLMRoleConfig, LLMRoleEnum, RoleFallbackEnum, RoleSourceEnum
from core.request_context import bind_request_context
from core.runtime_config import RuntimeConfig
from wiring.llm_turn_config import UserTurnConfig

STRUCTURED = ModelCapabilities(supports_structured_output=True)
CATALOG = {
    "local": {"qwen3:8b": STRUCTURED},
    "groq": {
        "openai/gpt-oss-120b": STRUCTURED,
        "llama-plain": ModelCapabilities(supports_structured_output=False),
    },
    "xai": {
        "grok-4.7": ModelCapabilities(
            supports_structured_output=True, reasoning=True, supports_reasoning_effort=True
        ),
        "grok-mini": STRUCTURED,
    },
}
GLOBAL_ROUTING = LLMRoleConfig(provider="local", model="qwen3:8b")
GLOBAL_QUERY = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")
GROK = {"provider": "xai", "model": "grok-4.7", "reasoning_effort": "low"}


@dataclass
class _Keys:
    """UserKeyPort: which users have their own key, which providers a global one."""

    own: set[tuple[str, str]] = field(default_factory=set)
    global_: set[str] = field(default_factory=lambda: {"groq"})

    async def user_status(self, user_id: str, provider: LLMProviderEnum) -> UserKeyStatus:
        has_own = (user_id, provider.value) in self.own
        return UserKeyStatus(
            provider=provider,
            has_own_key=has_own,
            global_available=provider.value in self.global_,
            version=1 if has_own else 0,
        )


class _Runtime:
    def __init__(self, **flags: Any) -> None:
        self.flags = {"llm_user_overrides_enabled": True, "llm_user_api_keys_enabled": True}
        self.flags.update(flags)
        self.sources = {"llm.routing": "env", "llm.query": "db"}

    def current(self) -> RuntimeConfig:
        return RuntimeConfig(llm_routing=GLOBAL_ROUTING, llm_query=GLOBAL_QUERY, **self.flags)

    async def snapshot(self) -> RuntimeConfig:
        return self.current()

    def effective(self) -> dict[str, Any]:
        return {key: SimpleNamespace(source=source) for key, source in self.sources.items()}


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def user(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    """A fresh user id; cleanup deletes only its role rows."""

    user_id = f"user_{uuid.uuid4().hex}"
    yield user_id
    async with factory() as session:
        await session.execute(
            delete(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id == user_id)
        )
        await session.commit()


def _service(
    session: AsyncSession,
    *,
    runtime: _Runtime | None = None,
    keys: _Keys | None = None,
    credentials: Any = None,
) -> UserLLMSettingsService:
    return UserLLMSettingsService(
        session,
        runtime=runtime or _Runtime(),
        resolver=UserRoleResolver(catalog=CATALOG, keys=keys or _Keys()),
        credentials=credentials or MagicMock(),
        limiter=WriteRateLimiter(limit=100, window_seconds=60),
    )


async def _choose(factory, user: str, role: str = "query", value=None, **kwargs: Any):
    async with factory() as session:
        return await _service(session, **kwargs).set_role(
            user_id=user, role=role, value=value or GROK, expected_version=0
        )


def _role(view, role: LLMRoleEnum):
    return next(r for r in view.roles if r.role is role)


# -- role choices ------------------------------------------------------------------


async def test_a_users_choice_wins_when_its_provider_has_a_key_for_them(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})

    view = await _choose(factory, user, keys=keys)

    query = _role(view, LLMRoleEnum.QUERY)
    assert query.effective.source is RoleSourceEnum.USER
    assert query.effective.config.model == "grok-4.7"
    assert query.effective.fallback_reason is None
    assert query.version == 1
    # The other role keeps the default, with where it came from.
    routing = _role(view, LLMRoleEnum.ROUTING)
    assert (routing.effective.source, routing.effective.config) == (
        RoleSourceEnum.ENV,
        GLOBAL_ROUTING,
    )


async def test_the_global_source_is_an_admins_value(factory, user) -> None:
    async with factory() as session:
        view = await _service(session).settings(user)

    assert _role(view, LLMRoleEnum.QUERY).effective.source is RoleSourceEnum.GLOBAL
    assert _role(view, LLMRoleEnum.ROUTING).effective.source is RoleSourceEnum.ENV


async def test_a_choice_needs_a_key_available_to_the_user(factory, user) -> None:
    with pytest.raises(SettingValidationError, match="no API key"):
        await _choose(factory, user)


async def test_a_choice_on_a_provider_with_a_global_key_needs_no_own_key(factory, user) -> None:
    view = await _choose(factory, user, value={"provider": "groq", "model": "openai/gpt-oss-120b"})

    assert _role(view, LLMRoleEnum.QUERY).effective.source is RoleSourceEnum.USER


@pytest.mark.parametrize(
    "value",
    [
        {"provider": "xai", "model": "not-in-catalog"},
        # Both roles call generate_structured(): a model without it can't be chosen.
        {"provider": "groq", "model": "llama-plain"},
    ],
)
async def test_a_choice_must_be_an_allowed_structured_catalog_model(factory, user, value) -> None:
    with pytest.raises(SettingValidationError, match="isn't available"):
        await _choose(factory, user, value=value, keys=_Keys(own={(user, "xai")}))


async def test_the_allowlist_limits_choices(factory, user) -> None:
    runtime = _Runtime(llm_user_allowed_models={"xai": ("grok-mini",)})
    keys = _Keys(own={(user, "xai")})

    with pytest.raises(SettingValidationError):
        await _choose(factory, user, runtime=runtime, keys=keys)
    view = await _choose(
        factory, user, value={"provider": "xai", "model": "grok-mini"}, runtime=runtime, keys=keys
    )

    assert _role(view, LLMRoleEnum.QUERY).effective.config.model == "grok-mini"
    xai = next(p for p in view.providers if p.provider == "xai")
    assert [m.id for m in xai.models] == ["grok-mini"]
    # A provider the allowlist doesn't name offers nothing.
    assert next(p for p in view.providers if p.provider == "groq").models == ()


async def test_a_stale_version_is_a_conflict(factory, user) -> None:
    await _choose(factory, user, keys=_Keys(own={(user, "xai")}))

    with pytest.raises(SettingVersionConflictError) as caught:
        await _choose(factory, user, keys=_Keys(own={(user, "xai")}))

    assert caught.value.details["current_version"] == 1


async def test_dropping_a_choice_restores_the_default(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)

    async with factory() as session:
        view = await _service(session, keys=keys).delete_role(
            user_id=user, role="query", expected_version=1
        )

    query = _role(view, LLMRoleEnum.QUERY)
    assert (query.effective.source, query.choice, query.version) == (RoleSourceEnum.GLOBAL, None, 0)


async def test_an_unknown_role_is_refused(factory, user) -> None:
    with pytest.raises(SettingValidationError, match="Unknown LLM role"):
        await _choose(factory, user, role="judge")


# -- fallbacks: never fail, say why ------------------------------------------------------


async def test_a_choice_whose_key_went_away_falls_back_with_no_key(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)
    keys.own.clear()

    async with factory() as session:
        view = await _service(session, keys=keys).settings(user)

    query = _role(view, LLMRoleEnum.QUERY)
    assert query.effective.config == GLOBAL_QUERY
    assert query.effective.source is RoleSourceEnum.GLOBAL
    assert query.effective.fallback_reason is RoleFallbackEnum.NO_KEY
    assert query.choice is not None and query.choice.model == "grok-4.7"


async def test_an_own_key_ignored_by_the_flag_falls_back_with_no_key(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)

    async with factory() as session:
        view = await _service(
            session, keys=keys, runtime=_Runtime(llm_user_api_keys_enabled=False)
        ).settings(user)

    assert _role(view, LLMRoleEnum.QUERY).effective.fallback_reason is RoleFallbackEnum.NO_KEY


async def test_a_model_no_longer_allowed_falls_back(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)

    async with factory() as session:
        view = await _service(
            session, keys=keys, runtime=_Runtime(llm_user_allowed_models={"xai": ("grok-mini",)})
        ).settings(user)

    query = _role(view, LLMRoleEnum.QUERY)
    assert query.effective.config == GLOBAL_QUERY
    assert query.effective.fallback_reason is RoleFallbackEnum.MODEL_NOT_ALLOWED


# -- flags -------------------------------------------------------------------------------


async def test_role_routes_are_403_while_overrides_are_off(factory, user) -> None:
    runtime = _Runtime(llm_user_overrides_enabled=False)
    async with factory() as session:
        service = _service(session, runtime=runtime)
        with pytest.raises(LLMUserSettingsDisabledError) as caught:
            await service.settings(user)
        with pytest.raises(LLMUserSettingsDisabledError):
            await service.set_role(user_id=user, role="query", value=GROK, expected_version=0)
    assert caught.value.status_code == 403
    assert caught.value.error_code == "LLM_USER_SETTINGS_DISABLED"


async def test_key_routes_are_403_while_user_keys_are_off(factory, user) -> None:
    async with factory() as session:
        service = _service(session, runtime=_Runtime(llm_user_api_keys_enabled=False))
        with pytest.raises(LLMUserSettingsDisabledError):
            await service.providers(user)
        with pytest.raises(LLMUserSettingsDisabledError):
            service.transport_key()
        with pytest.raises(LLMUserSettingsDisabledError):
            await service.test_key(user_id=user, provider="xai")


# -- own keys ------------------------------------------------------------------------------


async def test_a_key_is_set_and_deleted_as_the_users_own(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)
    credentials = MagicMock()
    credentials.user_providers = AsyncMock(
        return_value=[await keys.user_status(user, LLMProviderEnum.XAI)]
    )

    async def deleted(**_kwargs: Any) -> None:
        keys.own.clear()

    credentials.set = AsyncMock(return_value=None)
    credentials.delete = AsyncMock(side_effect=deleted)
    async with factory() as session:
        service = _service(session, keys=keys, credentials=credentials)
        status = await service.set_key(
            user_id=user,
            provider="xai",
            kid="t1",
            ciphertext_b64="c2VhbGVk",
            expected_version=0,
            request_id="req-1",
        )
        view = await service.delete_key(
            user_id=user, provider="xai", expected_version=1, request_id="req-2"
        )

    assert status.has_own_key is True
    assert credentials.set.await_args.kwargs["owner_user_id"] == user
    assert credentials.set.await_args.kwargs["actor_user_id"] == user
    assert credentials.delete.await_args.kwargs["owner_user_id"] == user
    # The resulting effective config: the choice on xai now falls back.
    assert _role(view, LLMRoleEnum.QUERY).effective.fallback_reason is RoleFallbackEnum.NO_KEY


async def test_a_users_key_test_uses_their_own_key(factory, user) -> None:
    credentials = MagicMock()
    credentials.test = AsyncMock()
    async with factory() as session:
        await _service(session, credentials=credentials).test_key(user_id=user, provider="xai")

    credentials.test.assert_awaited_once_with(provider="xai", user_id=user, own_key=True)


# -- the turn's config (wiring/llm_turn_config.py) ---------------------------------------------


def _turn_config(factory, *, runtime: _Runtime, keys: _Keys) -> UserTurnConfig:
    return UserTurnConfig(
        runtime=runtime,  # type: ignore[arg-type]
        resolver=UserRoleResolver(catalog=CATALOG, keys=keys),
        session_factory=factory,
    )


async def _turn(config: UserTurnConfig, user_id: str | None) -> RuntimeConfig:
    with bind_request_context() as context:
        context.user_id = user_id
        return await config()


async def test_a_turn_runs_with_the_users_choice(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)

    config = await _turn(_turn_config(factory, runtime=_Runtime(), keys=keys), user)

    assert config.llm_query == LLMRoleConfig(
        provider="xai", model="grok-4.7", reasoning_effort="low"
    )
    assert config.llm_routing == GLOBAL_ROUTING


async def test_another_users_turn_and_a_turn_with_no_user_use_the_global_roles(
    factory, user
) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)
    turn_config = _turn_config(factory, runtime=_Runtime(), keys=keys)

    assert (await _turn(turn_config, f"user_{uuid.uuid4().hex}")).llm_query == GLOBAL_QUERY
    assert (await _turn(turn_config, None)).llm_query == GLOBAL_QUERY


async def test_a_turn_ignores_the_users_choice_while_overrides_are_off(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)
    runtime = _Runtime(llm_user_overrides_enabled=False)

    config = await _turn(_turn_config(factory, runtime=runtime, keys=keys), user)

    assert config.llm_query == GLOBAL_QUERY
    # Not deleted: on again, it applies again.
    runtime.flags["llm_user_overrides_enabled"] = True
    config = await _turn(_turn_config(factory, runtime=runtime, keys=keys), user)
    assert config.llm_query.model == "grok-4.7"


async def test_a_turn_whose_choice_lost_its_key_runs_on_the_global_role(factory, user) -> None:
    keys = _Keys(own={(user, "xai")})
    await _choose(factory, user, keys=keys)
    keys.own.clear()

    config = await _turn(_turn_config(factory, runtime=_Runtime(), keys=keys), user)

    assert config.llm_query == GLOBAL_QUERY


async def test_a_turn_whose_choices_cannot_be_read_runs_on_the_global_roles(user, caplog) -> None:
    def broken() -> AsyncSession:
        raise ConnectionError("db down")

    turn_config = UserTurnConfig(
        runtime=_Runtime(),  # type: ignore[arg-type]
        resolver=UserRoleResolver(catalog=CATALOG, keys=_Keys()),
        session_factory=broken,
    )

    config = await _turn(turn_config, user)

    assert config.llm_query == GLOBAL_QUERY
    assert "could not be read" in caplog.text


# -- a saved choice that no longer qualifies -----------------------------------------


async def _store_choice(factory, user: str, provider: str, model: str) -> None:
    """Written directly: a choice saved before the catalog changed."""

    async with factory() as session:
        session.add(UserLLMRoleSetting(user_id=user, role="query", provider=provider, model=model))
        await session.commit()


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("xai", "grok-retired"),  # no longer in the catalog
        ("groq", "llama-plain"),  # in the catalog, without structured output
    ],
    ids=["left-the-catalog", "no-structured-output"],
)
async def test_a_saved_choice_that_no_longer_qualifies_falls_back(
    factory, user, provider: str, model: str
) -> None:
    await _store_choice(factory, user, provider, model)
    keys = _Keys(own={(user, "xai")}, global_={"groq", "xai"})

    async with factory() as session:
        view = await _service(session, keys=keys).settings(user)
    config = await _turn(_turn_config(factory, runtime=_Runtime(), keys=keys), user)

    query = _role(view, LLMRoleEnum.QUERY)
    assert query.effective.config == GLOBAL_QUERY
    assert query.effective.fallback_reason is RoleFallbackEnum.MODEL_NOT_ALLOWED
    assert query.choice is not None and query.choice.model == model
    assert config.llm_query == GLOBAL_QUERY


async def test_the_choosable_models_have_structured_output_for_both_roles(factory, user) -> None:
    """The web app fills both role selects from this list."""

    async with factory() as session:
        view = await _service(session).settings(user)

    offered = {(p.provider, m.id) for p in view.providers for m in p.models}
    assert ("groq", "llama-plain") not in offered
    assert ("groq", "openai/gpt-oss-120b") in offered
