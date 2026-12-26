"""
A user's own LLM settings (application/services/user_llm_settings.py), the
users' role-pick cache (UserRolePicks) and what a turn runs with
(wiring/llm_turn_config.py), over the unit database with a fixed model
catalog: the global default for both roles, a pick of a ready model, picks
refused when not ready, a stale pick falling back on read, per-user
isolation, and the Redis cache (hit, miss, write-through, the no-pick
value, Redis down, a failed write dropping the key).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from application.services.system_settings import WriteRateLimiter
from application.services.user_llm_settings import (
    PICKS_TTL_S,
    UserLLMSettingsService,
    UserRolePicks,
    UserRoleResolver,
    picks_cache_key,
)
from config.llm_providers import default_llm_providers
from config.model_catalog import default_model_catalog
from core.exceptions.credentials import LLMModelNotFoundError, LLMModelNotSelectableError
from core.exceptions.settings import LLMUserSettingsDisabledError, SettingValidationError
from core.llm_models import LATEST_MODEL, CatalogModel, ModelCatalog, ModelStatusEnum
from core.llm_roles import LLMRoleConfig, RoleFallbackEnum, RoleSourceEnum
from core.request_context import bind_request_context
from core.runtime_config import RuntimeConfig
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.llm_turn_config import UserTurnConfig

ROUTING = LLMRoleConfig(provider="local", model="qwen3:8b", reasoning_effort="low")
QUERY = LLMRoleConfig(provider="local", model="qwen3:8b", temperature=0.1)
GROQ_KEY = {"groq": "gsk-test-key-1111"}

GPT = CatalogModel(
    id="lpm_gpt", provider="groq", model="openai/gpt-oss-120b", status=ModelStatusEnum.READY
)
QWEN = CatalogModel(
    id="lpm_qwen", provider="groq", model="qwen/qwen3-32b", status=ModelStatusEnum.READY
)
NEW = CatalogModel(
    id="lpm_new", provider="groq", model="groq/new", status=ModelStatusEnum.NEEDS_CHECK
)
GROK = CatalogModel(id="lpm_grok", provider="xai", model="grok-4.7", status=ModelStatusEnum.READY)
LOCAL = CatalogModel(
    id="lpm_local", provider="local", model="qwen3:8b", status=ModelStatusEnum.READY
)


class _Runtime:
    def __init__(
        self,
        *,
        overrides: bool = True,
        routing: LLMRoleConfig = ROUTING,
        query: LLMRoleConfig = QUERY,
    ) -> None:
        self.overrides = overrides
        self.routing = routing
        self.query = query

    def current(self) -> RuntimeConfig:
        return RuntimeConfig(
            llm_routing=self.routing,
            llm_query=self.query,
            local_model="qwen3:8b",
            llm_user_overrides_enabled=self.overrides,
        )

    async def snapshot(self) -> RuntimeConfig:
        return self.current()


@dataclass
class _Catalog:
    models: list[CatalogModel] = field(default_factory=lambda: [GPT, QWEN, NEW, GROK, LOCAL])

    async def catalog(self) -> ModelCatalog:
        return ModelCatalog.of(self.models)


@dataclass
class _Cache:
    """A Redis stand-in; ``down`` raises on every call, ``fail_set`` on writes."""

    values: dict[str, Any] = field(default_factory=dict)
    ttls: dict[str, int] = field(default_factory=dict)
    down: bool = False
    fail_set: bool = False

    async def get(self, key: str) -> Any | None:
        if self.down:
            raise ConnectionError("redis down")
        return self.values.get(key)

    async def set(self, key: str, value: Any, ttl: int = 3600) -> None:
        if self.down or self.fail_set:
            raise ConnectionError("redis down")
        self.values[key] = dict(value)
        self.ttls[key] = ttl

    async def delete(self, key: str) -> None:
        if self.down:
            raise ConnectionError("redis down")
        self.values.pop(key, None)


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _cleanup(factory: async_sessionmaker[AsyncSession], user_id: str) -> None:
    async with factory() as session:
        await session.execute(
            delete(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id == user_id)
        )
        await session.commit()


@pytest_asyncio.fixture
async def user(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    """A fresh user id; cleanup deletes only its rows."""

    user_id = f"user_{uuid.uuid4().hex}"
    yield user_id
    await _cleanup(factory, user_id)


@pytest_asyncio.fixture
async def other(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    user_id = f"user_{uuid.uuid4().hex}"
    yield user_id
    await _cleanup(factory, user_id)


def _resolver(
    keys: StaticCredentialStore | None = None, catalog: Any | None = None
) -> UserRoleResolver:
    return UserRoleResolver(
        keys=keys if keys is not None else StaticCredentialStore(GROQ_KEY),
        catalog=catalog or _Catalog(),
        providers=default_llm_providers(),
        model_capabilities=default_model_catalog(),
    )


def _service(
    session: AsyncSession,
    *,
    keys: StaticCredentialStore | None = None,
    catalog: _Catalog | None = None,
    runtime: _Runtime | None = None,
    cache: _Cache | None = None,
) -> UserLLMSettingsService:
    return UserLLMSettingsService(
        session,
        runtime=runtime or _Runtime(),
        resolver=_resolver(keys, catalog),
        picks=UserRolePicks(cache=cache),
        limiter=WriteRateLimiter(limit=1000, window_seconds=60),
    )


async def _turn(
    factory: async_sessionmaker[AsyncSession],
    user_id: str | None,
    *,
    keys: StaticCredentialStore | None = None,
    catalog: Any | None = None,
    runtime: _Runtime | None = None,
    cache: _Cache | None = None,
) -> RuntimeConfig:
    turn = UserTurnConfig(
        runtime=runtime or _Runtime(),  # type: ignore[arg-type]
        resolver=_resolver(keys, catalog),
        picks=UserRolePicks(cache=cache),
        session_factory=factory,
    )
    with bind_request_context() as context:
        context.user_id = user_id
        return await turn()


async def _pick(factory, user: str, role: str, model_id: str | None, **kwargs: Any) -> Any:
    async with factory() as session:
        return await _service(session, **kwargs).set_role(
            user_id=user, role=role, model_id=model_id
        )


# -- the default --------------------------------------------------------------------------


async def test_with_no_pick_both_roles_follow_the_global_default(factory, user) -> None:
    async with factory() as session:
        view = await _service(session).settings(user)

    for role, tuning in ((view.planning, ROUTING), (view.answer, QUERY)):
        effective = role.effective
        assert (effective.config, effective.source) == (tuning, RoleSourceEnum.GLOBAL)
        assert effective.picked_model_id is None and effective.fallback_reason is None
        assert role.default.config == tuning
        assert role.default_is_latest is False
        assert role.picked is None
    assert view.overrides_enabled is True
    # Every provider, usable when local or its key works.
    # (The first four of the spec: one added later doesn't change this.)
    assert [(p.provider, p.label, p.usable) for p in view.providers][:4] == [
        ("local", "Local", True),
        ("groq", "Groq", True),
        ("xai", "Grok (xAI)", False),
        ("anthropic", "Anthropic", False),
    ]
    # Per provider, every ready model it can pick, newest first (no dates
    # here: the model id descending); not the unchecked one, none for xai.
    assert {
        provider: [item.model.id for item in models]
        for provider, models in view.models_by_provider.items()
        if provider in ("local", "groq", "xai", "anthropic")
    } == {"local": ["lpm_local"], "groq": ["lpm_qwen", "lpm_gpt"], "xai": [], "anthropic": []}


async def test_models_are_listed_newest_first_with_latest_marked(factory, user) -> None:
    older = replace(GPT, provider_created_at=datetime(2025, 1, 1, tzinfo=UTC))
    newer = replace(QWEN, id="lpm_newer", provider_created_at=datetime(2026, 1, 1, tzinfo=UTC))
    catalog = _Catalog(models=[older, QWEN, newer, LOCAL])
    async with factory() as session:
        view = await _service(session, catalog=catalog).settings(user)

    groq = view.models_by_provider["groq"]
    # Dated before undated, newer first.
    assert [item.model.id for item in groq] == ["lpm_newer", "lpm_gpt", "lpm_qwen"]
    assert [item.is_latest for item in groq] == [True, False, False]


async def test_a_global_latest_default_is_shown_as_latest(factory, user) -> None:
    runtime = _Runtime(query=LLMRoleConfig(provider="groq", model=LATEST_MODEL))
    async with factory() as session:
        view = await _service(session, runtime=runtime).settings(user)

    assert view.answer.default_is_latest is True
    # Neither has a date: the model id descending breaks the tie.
    assert view.answer.default.model_id == "lpm_qwen"
    assert {item.model.id: item.is_latest for item in view.models_by_provider["groq"]}["lpm_qwen"]


async def test_a_turn_with_no_user_or_no_pick_runs_the_global_default(factory, user) -> None:
    for user_id in (None, user):
        config = await _turn(factory, user_id)
        assert (config.llm_routing, config.llm_query) == (ROUTING, QUERY)


# -- picking ------------------------------------------------------------------------------


async def test_a_ready_pick_is_used_by_the_settings_and_the_turn(factory, user) -> None:
    view = await _pick(factory, user, "query", "lpm_gpt")

    answer = view.answer.effective
    assert (answer.source, answer.model_id, answer.picked_model_id) == (
        RoleSourceEnum.USER,
        "lpm_gpt",
        "lpm_gpt",
    )
    # The global role's tuning is kept.
    # QUERY sets no reasoning_effort: gpt-oss gets the catalog's default.
    assert answer.config == replace(
        QUERY, provider="groq", model="openai/gpt-oss-120b", reasoning_effort="low"
    )
    assert view.planning.effective.source is RoleSourceEnum.GLOBAL
    assert view.answer.picked == GPT
    assert view.planning.picked is None

    config = await _turn(factory, user)
    assert (config.llm_query.provider, config.llm_query.model) == ("groq", "openai/gpt-oss-120b")
    assert config.llm_routing == ROUTING


async def test_null_puts_the_role_back_on_the_default(factory, user) -> None:
    await _pick(factory, user, "routing", "lpm_gpt")
    view = await _pick(factory, user, "routing", None)

    assert view.planning.effective.source is RoleSourceEnum.GLOBAL
    assert view.planning.effective.picked_model_id is None
    assert view.planning.picked is None


@pytest.mark.parametrize(
    ("model_id", "error"),
    [("lpm_new", LLMModelNotSelectableError), ("lpm_missing", LLMModelNotFoundError)],
)
async def test_only_a_ready_model_can_be_picked(factory, user, model_id, error) -> None:
    with pytest.raises(error):
        await _pick(factory, user, "query", model_id)
    async with factory() as session:
        view = await _service(session).settings(user)
    assert view.answer.effective.picked_model_id is None


async def test_an_unknown_role_is_refused(factory, user) -> None:
    with pytest.raises(SettingValidationError):
        await _pick(factory, user, "planner", "lpm_gpt")


async def test_picks_are_refused_while_overrides_are_off(factory, user) -> None:
    with pytest.raises(LLMUserSettingsDisabledError):
        await _pick(factory, user, "query", "lpm_gpt", runtime=_Runtime(overrides=False))


async def test_a_stored_pick_is_ignored_while_overrides_are_off(factory, user) -> None:
    await _pick(factory, user, "query", "lpm_gpt")
    config = await _turn(factory, user, runtime=_Runtime(overrides=False))
    assert config.llm_query == QUERY


async def test_while_overrides_are_off_the_settings_show_the_defaults_only(factory, user) -> None:
    await _pick(factory, user, "query", "lpm_gpt")
    async with factory() as session:
        view = await _service(session, runtime=_Runtime(overrides=False)).settings(user)

    assert view.overrides_enabled is False
    assert (view.answer.effective.source, view.answer.picked) == (RoleSourceEnum.GLOBAL, None)
    assert view.answer.effective.config == QUERY
    assert view.models_by_provider == {}


# -- fallback on read ---------------------------------------------------------------------


async def test_a_pick_whose_key_is_removed_falls_back_and_returns_with_the_key(
    factory, user
) -> None:
    keys = StaticCredentialStore(GROQ_KEY)
    await _pick(factory, user, "query", "lpm_gpt", keys=keys)
    keys.keys.clear()

    async with factory() as session:
        view = await _service(session, keys=keys).settings(user)
    answer = view.answer.effective
    assert (answer.source, answer.fallback_reason, answer.picked_model_id) == (
        RoleSourceEnum.GLOBAL,
        RoleFallbackEnum.NO_KEY,
        "lpm_gpt",
    )
    config = await _turn(factory, user, keys=keys)
    assert config.llm_query == QUERY

    keys.keys.update(GROQ_KEY)
    config = await _turn(factory, user, keys=keys)
    assert config.llm_query.provider == "groq"


async def test_a_stale_pick_of_a_retired_model_falls_back_on_read(factory, user) -> None:
    catalog = _Catalog()
    await _pick(factory, user, "query", "lpm_gpt", catalog=catalog)
    catalog.models = [replace(GPT, status=ModelStatusEnum.RETIRED), LOCAL]

    async with factory() as session:
        view = await _service(session, catalog=catalog).settings(user)
    assert view.answer.effective.fallback_reason is RoleFallbackEnum.MODEL_RETIRED
    # Still shown as the pick (unavailable), never in the pickable models.
    assert view.answer.picked is not None and view.answer.picked.id == "lpm_gpt"
    assert view.models_by_provider["groq"] == ()
    config = await _turn(factory, user, catalog=catalog)
    assert config.llm_query == QUERY


async def test_a_model_switched_off_is_not_offered_picked_or_run(factory, user) -> None:
    """``enabled: false`` in the spec, for a model whose row is still ``ready``."""

    off = default_model_catalog()
    off["groq"][GPT.model] = off["groq"][GPT.model].model_copy(update={"enabled": False})
    resolver = UserRoleResolver(
        keys=StaticCredentialStore(GROQ_KEY),
        catalog=_Catalog([GPT, LOCAL]),
        providers=default_llm_providers(),
        model_capabilities=off,
    )
    async with factory() as session:
        service = UserLLMSettingsService(
            session,
            runtime=_Runtime(),
            resolver=resolver,
            picks=UserRolePicks(cache=None),
            limiter=WriteRateLimiter(limit=1000, window_seconds=60),
        )
        view = await service.settings(user)
        assert view.models_by_provider["groq"] == ()
        for role in ("routing", "query"):
            with pytest.raises(LLMModelNotSelectableError):
                await service.set_role(user_id=user, role=role, model_id=GPT.id)

    stored = {"routing": GPT.id, "query": GPT.id}
    for model, picks, reason in (
        # A pick stored before it was switched off, then the global default.
        (None, stored, RoleFallbackEnum.MODEL_DISABLED),
        (GPT.model, None, RoleFallbackEnum.MODEL_DISABLED),
        (LATEST_MODEL, None, RoleFallbackEnum.NO_READY_MODEL),
    ):
        default = QUERY if model is None else LLMRoleConfig(provider="groq", model=model)
        config = _Runtime(routing=default, query=default).current()
        resolved = await resolver.resolve(config=config, picks=picks)
        for role in resolved.roles.values():
            assert (role.config.provider, role.config.model) == ("local", "qwen3:8b")
            assert role.fallback_reason is reason


async def test_a_turn_whose_roles_cannot_be_resolved_runs_latest_on_local(factory, user) -> None:
    class _Broken:
        async def catalog(self) -> ModelCatalog:
            raise RuntimeError("db down")

    runtime = _Runtime(query=LLMRoleConfig(provider="groq", model=LATEST_MODEL, temperature=0.3))
    config = await _turn(factory, user, catalog=_Broken(), runtime=runtime)
    assert config.llm_query == LLMRoleConfig(provider="local", model="qwen3:8b", temperature=0.3)
    assert config.llm_routing == ROUTING


# -- isolation ----------------------------------------------------------------------------


async def test_one_users_pick_never_reaches_another(factory, user, other) -> None:
    cache = _Cache()
    await _pick(factory, user, "query", "lpm_gpt", cache=cache)
    await _pick(factory, other, "query", "lpm_qwen", cache=cache)

    mine = await _turn(factory, user, cache=cache)
    theirs = await _turn(factory, other, cache=cache)
    assert mine.llm_query.model == "openai/gpt-oss-120b"
    assert theirs.llm_query.model == "qwen/qwen3-32b"
    assert cache.values[picks_cache_key(user)]["query"] == "lpm_gpt"
    assert cache.values[picks_cache_key(other)]["query"] == "lpm_qwen"


# -- the pick cache -----------------------------------------------------------------------


async def test_a_miss_reads_the_database_and_caches_even_no_picks(factory, user) -> None:
    cache = _Cache()
    async with factory() as session:
        picks = await UserRolePicks(cache=cache).read(session, user)

    assert picks == {"routing": None, "query": None, "routing_effort": None, "query_effort": None}
    assert cache.values[picks_cache_key(user)] == {
        "routing": None,
        "query": None,
        "routing_effort": None,
        "query_effort": None,
    }
    assert cache.ttls[picks_cache_key(user)] == PICKS_TTL_S


async def test_a_hit_does_not_read_the_database(user) -> None:
    cache = _Cache(
        values={
            picks_cache_key(user): {
                "routing": "lpm_gpt",
                "query": None,
                "routing_effort": None,
                "query_effort": None,
            }
        }
    )

    class _NoDatabase:
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("the database was read on a hit")

    picks = await UserRolePicks(cache=cache).read(_NoDatabase(), user)  # type: ignore[arg-type]
    assert picks == {
        "routing": "lpm_gpt",
        "query": None,
        "routing_effort": None,
        "query_effort": None,
    }


async def test_a_cached_value_without_efforts_is_a_miss(factory, user) -> None:
    # Cached before efforts existed: read again from the database.
    cache = _Cache(values={picks_cache_key(user): {"routing": "lpm_gpt", "query": None}})
    async with factory() as session:
        picks = await UserRolePicks(cache=cache).read(session, user)
    assert picks == {"routing": None, "query": None, "routing_effort": None, "query_effort": None}


async def test_a_malformed_cached_value_is_a_miss(factory, user) -> None:
    cache = _Cache(values={picks_cache_key(user): {"query": 3}})
    async with factory() as session:
        picks = await UserRolePicks(cache=cache).read(session, user)
    assert picks == {"routing": None, "query": None, "routing_effort": None, "query_effort": None}


async def test_a_pick_is_written_through_after_the_commit(factory, user) -> None:
    cache = _Cache()
    await _pick(factory, user, "routing", "lpm_gpt", cache=cache)
    assert cache.values[picks_cache_key(user)] == {
        "routing": "lpm_gpt",
        "query": None,
        "routing_effort": None,
        "query_effort": None,
    }

    await _pick(factory, user, "routing", None, cache=cache)
    assert cache.values[picks_cache_key(user)] == {
        "routing": None,
        "query": None,
        "routing_effort": None,
        "query_effort": None,
    }


async def test_with_redis_down_reads_and_writes_use_the_database(factory, user) -> None:
    cache = _Cache(down=True)
    view = await _pick(factory, user, "query", "lpm_gpt", cache=cache)
    assert view.answer.effective.model_id == "lpm_gpt"

    config = await _turn(factory, user, cache=cache)
    assert config.llm_query.model == "openai/gpt-oss-120b"
    assert cache.values == {}


async def test_a_failed_write_through_drops_the_cached_value(factory, user) -> None:
    cache = _Cache(values={picks_cache_key(user): {"routing": None, "query": None}})
    cache.fail_set = True
    await _pick(factory, user, "query", "lpm_gpt", cache=cache)

    # Not left stale: the next read goes to the database.
    assert picks_cache_key(user) not in cache.values
    cache.fail_set = False
    config = await _turn(factory, user, cache=cache)
    assert config.llm_query.model == "openai/gpt-oss-120b"


async def test_without_a_shared_cache_every_read_is_the_database(factory, user) -> None:
    await _pick(factory, user, "query", "lpm_gpt", cache=None)
    config = await _turn(factory, user, cache=None)
    assert config.llm_query.model == "openai/gpt-oss-120b"
