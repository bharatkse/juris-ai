"""
A user's own LLM settings (/me/settings/llm) and the role resolution every
turn runs: which model plans and which answers.

- The models are global (llm_provider_models, kept in step with each
  provider by LLMModelSyncService). A user may pick any ready one for
  either role, or follow the global default (llm.routing / llm.query: a
  model, or "latest"). Behind llm.user_overrides_enabled: while off a pick
  is refused (403) and stored picks are kept but ignored; the GET still
  answers (overrides_enabled false, no picks, no models) so the page can
  show the defaults.
- UserRoleResolver decides what a turn runs with, here (the GET view) and
  at turn start (wiring/llm_turn_config.py): the user's pick, else the
  global default, else the local default model, with the first link's
  fallback_reason (core.llm_roles.resolve_role). Database and key state
  only, from the in-process caches (ModelCatalogCache, the credential
  store): never a provider call, and the reason is computed on every read,
  never stored.
- UserRolePicks keeps each user's raw picks in Redis (juris:llm:user_roles:
  {user_id}, 1 h), users without a pick too, so a turn start doesn't read
  the database. Write-through after the database commit; a failed Redis
  write deletes the key (best effort) and the TTL bounds staleness. Redis
  down: the database, never a failed turn. Only the picks are cached: never
  a resolved model, a status or anything about a key. A pick whose model
  was retired or stopped being usable falls back at resolution, so a
  stale cached pick needs no invalidation (models are retired, never
  deleted).
- A pick may carry a reasoning effort (one of the values the model takes,
  config/llm_providers.yaml); none: "Auto", the model's
  default_reasoning_effort ("low" for the hosted reasoning models). It
  applies only while the pick is what runs.
- Cost-gated models (catalog cost_gated) are listed
  but can't be picked, and a stored pick of one falls back
  (model_disabled), until LLM_COST_GATED_MODELS_ENABLED.
- Owns its transaction.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.repositories.user_llm_role_setting import (
    UserLLMRoleSettingRepository,
)
from application.services.base import BaseService
from application.services.system_settings import WriteRateLimiter, write_limiter
from config.llm_providers import ProviderSpec
from config.model_budget import default_model_budgets
from config.model_catalog import (
    ModelCapabilities,
    capabilities_for,
    with_default_reasoning_effort,
)
from core.credentials import ProviderKeyStatus
from core.dto.inference import REASONING_EFFORTS, ReasoningEffort
from core.exceptions.credentials import LLMModelNotFoundError, LLMModelNotSelectableError
from core.exceptions.settings import LLMUserSettingsDisabledError, SettingValidationError
from core.llm_models import (
    LATEST_MODEL,
    LOCAL_PROVIDER,
    CatalogModel,
    KeyStatusEnum,
    ModelCatalog,
    ModelStatusEnum,
    newest_first,
)
from core.llm_roles import (
    EffectiveRole,
    LLMRoleConfig,
    LLMRoleEnum,
    RoleSourceEnum,
    resolve_role,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from core.runtime_config import RuntimeConfig

logger = get_logger(__name__)

OVERRIDES_SETTING = "llm.user_overrides_enabled"

PICKS_TTL_S = 3600
_ROLES = tuple(role.value for role in LLMRoleEnum)
_EFFORT_SUFFIX = "_effort"
# A user's picks: per role, the model id ("routing", "query") and its
# reasoning effort ("routing_effort", "query_effort"); None: the default / Auto.
_PICK_KEYS = (*_ROLES, *(f"{role}{_EFFORT_SUFFIX}" for role in _ROLES))

RolePicks = dict[str, str | None]


def effort_key(role: str) -> str:
    return f"{role}{_EFFORT_SUFFIX}"


def picks_cache_key(user_id: str) -> str:
    return f"juris:llm:user_roles:{user_id}"


class KeyStatusPort(Protocol):
    """A provider's shared key state, from the database and env only."""

    async def key_status(self, provider: str) -> ProviderKeyStatus: ...


class CatalogPort(Protocol):
    async def catalog(self) -> ModelCatalog: ...


class PicksCachePort(Protocol):
    """The raw cache backend (Redis): errors propagate, UserRolePicks handles them."""

    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl: int = ...) -> None: ...

    async def delete(self, key: str) -> None: ...


class RuntimeConfigPort(Protocol):
    def current(self) -> RuntimeConfig: ...


def _no_picks() -> RolePicks:
    return dict.fromkeys(_PICK_KEYS)


def _valid_picks(value: Any) -> RolePicks | None:
    # A value cached before efforts existed (only the role keys) is a miss:
    # read again from the database and re-cached in this shape.
    if not isinstance(value, dict) or set(value) != set(_PICK_KEYS):
        return None
    if not all(pick is None or isinstance(pick, str) for pick in value.values()):
        return None
    return {key: value[key] for key in _PICK_KEYS}


class UserRolePicks:
    """A user's raw role picks: Redis first, the database on a miss or an error."""

    def __init__(self, *, cache: PicksCachePort | None, ttl_s: int = PICKS_TTL_S) -> None:
        # None: no shared cache (CACHE_BACKEND=memory): an in-process copy
        # couldn't be invalidated across workers, so every read is the database.
        self._cache = cache
        self._ttl_s = ttl_s

    async def read(self, session: AsyncSession, user_id: str) -> RolePicks:
        cache_ok = self._cache is not None
        if self._cache is not None:
            try:
                cached = await self._cache.get(picks_cache_key(user_id))
            except Exception as exc:
                cache_ok = False
                self._failed("get", exc)
            else:
                picks = _valid_picks(cached)
                if picks is not None:
                    metrics.record_llm_user_roles_cache(result="hit")
                    return picks
                metrics.record_llm_user_roles_cache(result="miss")
        stored = await UserLLMRoleSettingRepository(session=session).picks(user_id)
        picks = _no_picks() | {key: stored.get(key) for key in _PICK_KEYS}
        if self._cache is not None and cache_ok:
            try:
                await self._cache.set(picks_cache_key(user_id), picks, ttl=self._ttl_s)
            except Exception as exc:
                self._failed("set", exc)
        return picks

    async def written(self, user_id: str, picks: RolePicks) -> None:
        """After the database commit: the new full value, or no key at all."""

        if self._cache is None:
            return
        key = picks_cache_key(user_id)
        try:
            await self._cache.set(key, picks, ttl=self._ttl_s)
        except Exception as exc:
            self._failed("set", exc)
            try:
                await self._cache.delete(key)
            except Exception:
                logger.warning(
                    "A user's cached LLM role picks could not be dropped; they expire within "
                    "the TTL.",
                    extra={"operation": "llm_user_roles_cache", "ttl_s": self._ttl_s},
                )

    @staticmethod
    def _failed(operation: str, exc: Exception) -> None:
        metrics.record_llm_user_roles_cache(result="error")
        logger.warning(
            "LLM role pick cache unavailable; reading the database.",
            extra={
                "operation": "llm_user_roles_cache",
                "cache_operation": operation,
                "error_type": type(exc).__name__,
            },
        )


async def key_statuses(
    keys: KeyStatusPort, providers: Mapping[str, ProviderSpec]
) -> dict[str, KeyStatusEnum]:
    """
    Every hosted provider's key state (from the credential store's cache);
    one that takes no key is always ready.
    """

    return {
        name: (await keys.key_status(name)).key_status if info.needs_key else KeyStatusEnum.READY
        for name, info in providers.items()
        if name != LOCAL_PROVIDER
    }


@dataclass(frozen=True, slots=True)
class ResolvedRoles:
    roles: dict[LLMRoleEnum, EffectiveRole]
    # The global default alone (the user's pick ignored), per role.
    defaults: dict[LLMRoleEnum, EffectiveRole]
    catalog: ModelCatalog
    keys: dict[str, KeyStatusEnum]


class UserRoleResolver:
    """
    What a turn runs with: shared by the turn config and the settings API.

    A resolved role with no reasoning_effort of its own gets its model's
    default_reasoning_effort (LLM_MODEL_CATALOG, ``model_capabilities``):
    "low" for the hosted reasoning models, so the effective role shows the
    effort it runs at. A role's own value always wins.
    """

    def __init__(
        self,
        *,
        keys: KeyStatusPort,
        catalog: CatalogPort,
        providers: Mapping[str, ProviderSpec],
        model_capabilities: Mapping[str, Mapping[str, ModelCapabilities]],
        cost_gated_enabled: bool = False,
    ) -> None:
        self._keys = keys
        self._catalog = catalog
        self._providers = providers
        self._capabilities = model_capabilities
        self._cost_gated_enabled = cost_gated_enabled
        self._disabled: frozenset[tuple[str, str]] = (
            frozenset()
            if cost_gated_enabled
            else frozenset(
                (provider, model)
                for provider, models in model_capabilities.items()
                for model, entry in models.items()
                if entry.cost_gated
            )
        )

        self._not_for_role: dict[LLMRoleEnum, frozenset[tuple[str, str]]] = {
            role: frozenset(
                (provider, model)
                for provider, models in model_capabilities.items()
                for model, entry in models.items()
                if not entry.serves(role)
            )
            for role in LLMRoleEnum
        }

    @property
    def providers(self) -> Mapping[str, ProviderSpec]:
        return self._providers

    def capabilities(self, provider: str, model: str) -> ModelCapabilities | None:
        return capabilities_for(self._capabilities, provider, model)

    def disabled(self, provider: str, model: str) -> bool:
        """Cost-gated while those are off: listed, not pickable."""

        return (provider, model) in self._disabled

    def roles(self, provider: str, model: str) -> tuple[LLMRoleEnum, ...]:
        """The roles the catalog lets the model serve (all, when it doesn't list it)."""

        return tuple(
            role for role in LLMRoleEnum if (provider, model) not in self._not_for_role[role]
        )

    def _with_user_effort(
        self, effective: EffectiveRole, effort: ReasoningEffort | None
    ) -> EffectiveRole:
        """The user's effort for their pick, when it is what runs and the model takes it."""

        if effort is None or effective.source is not RoleSourceEnum.USER:
            return effective
        entry = self.capabilities(effective.config.provider, effective.config.model)
        if entry is None or not entry.accepts_reasoning_effort(effort):
            return effective
        return replace(effective, config=replace(effective.config, reasoning_effort=effort))

    def with_default_effort(self, role: LLMRoleConfig) -> LLMRoleConfig:
        """``role`` with its model's default reasoning_effort when it sets none."""

        effort = with_default_reasoning_effort(
            self._capabilities, role.provider, role.model, role.reasoning_effort
        )
        return role if effort == role.reasoning_effort else replace(role, reasoning_effort=effort)

    def _with_default_effort(self, effective: EffectiveRole) -> EffectiveRole:
        config = self.with_default_effort(effective.config)
        return effective if config is effective.config else replace(effective, config=config)

    async def resolve(self, *, config: RuntimeConfig, picks: RolePicks | None) -> ResolvedRoles:
        """``picks``: the user's, or None (no user, or picks are off)."""

        catalog = await self._catalog.catalog()
        keys = await key_statuses(self._keys, self._providers)
        if not config.llm_user_overrides_enabled:
            picks = None
        roles: dict[LLMRoleEnum, EffectiveRole] = {}
        defaults: dict[LLMRoleEnum, EffectiveRole] = {}
        for role in LLMRoleEnum:
            global_role = config.llm_routing if role is LLMRoleEnum.ROUTING else config.llm_query
            defaults[role] = self._with_default_effort(
                resolve_role(
                    role=global_role,
                    local_model=config.local_model,
                    pick_id=None,
                    catalog=catalog,
                    keys=keys,
                    not_for_role=self._not_for_role[role],
                )
            )
            pick = picks.get(role.value) if picks is not None else None
            roles[role] = (
                defaults[role]
                if pick is None
                else self._with_default_effort(
                    self._with_user_effort(
                        resolve_role(
                            role=global_role,
                            local_model=config.local_model,
                            pick_id=pick,
                            catalog=catalog,
                            keys=keys,
                            disabled=self._disabled,
                            not_for_role=self._not_for_role[role],
                        ),
                        _effort(picks.get(effort_key(role.value))) if picks is not None else None,
                    )
                )
            )
        return ResolvedRoles(roles=roles, defaults=defaults, catalog=catalog, keys=keys)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """What the picker shows about a model (catalog and budget; None: unknown)."""

    # The catalog's name for it; None: shown by its id.
    label: str | None = None
    # The roles it may be picked for.
    roles: tuple[LLMRoleEnum, ...] = tuple(LLMRoleEnum)
    # A listed model passed a check that asks for structured output.
    supports_structured_output: bool = True
    # Whether it reasons before answering (None: unknown).
    reasoning: bool | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None
    # The efforts a user may pick for it (empty: no effort selector).
    reasoning_efforts: tuple[ReasoningEffort, ...] = ()
    # What "Auto" runs at (None: the provider's own default).
    default_reasoning_effort: ReasoningEffort | None = None


@dataclass(frozen=True, slots=True)
class PickableModel:
    model: CatalogModel
    is_latest: bool
    info: ModelInfo = ModelInfo()
    # False: listed but not pickable now (cost-gated while those are off).
    selectable: bool = True


@dataclass(frozen=True, slots=True)
class UserProviderView:
    provider: str
    label: str
    # Local, or its shared key works: its models can be picked.
    usable: bool
    # Why not usable: no_key (none configured) or key_invalid.
    unavailable_reason: KeyStatusEnum | None = None
    # Whether its key can be entered in Settings -> Models (false: server only).
    key_entry: bool = True
    # The server env var that holds its key (None: it has none).
    key_env: str | None = None
    # Whether "latest" can be its global default.
    supports_latest: bool = True
    # One line to show beside it.
    hint: str | None = None


@dataclass(frozen=True, slots=True)
class UserRoleView:
    effective: EffectiveRole
    default: EffectiveRole
    # The global default's setting is "latest".
    default_is_latest: bool
    # The user's pick, in use or not; None: none (or picks are off), or a
    # model no longer in the list.
    picked: CatalogModel | None
    # The effort stored with the pick; None: Auto (the model's default).
    picked_reasoning_effort: ReasoningEffort | None = None


@dataclass(frozen=True, slots=True)
class UserLLMSettingsView:
    overrides_enabled: bool
    planning: UserRoleView
    answer: UserRoleView
    providers: tuple[UserProviderView, ...]
    # Per provider, the models that can be picked, newest first.
    models_by_provider: dict[str, tuple[PickableModel, ...]]


def model_info(resolver: UserRoleResolver, model: CatalogModel) -> ModelInfo:
    entry = resolver.capabilities(model.provider, model.model)
    budget = default_model_budgets().get(model.model)
    window = budget.context_window if budget else None
    output_cap = budget.max_output_tokens if budget else None
    if entry is None:
        return ModelInfo(context_window=window, max_output_tokens=output_cap)
    return ModelInfo(
        label=entry.label,
        roles=resolver.roles(model.provider, model.model),
        supports_structured_output=entry.supports_structured_output,
        reasoning=entry.reasoning,
        context_window=window,
        max_output_tokens=output_cap,
        input_price_per_mtok=entry.input_price_per_mtok,
        output_price_per_mtok=entry.output_price_per_mtok,
        reasoning_efforts=entry.reasoning_efforts if entry.supports_reasoning_effort else (),
        default_reasoning_effort=entry.default_reasoning_effort,
    )


def pickable(model: CatalogModel, keys: Mapping[str, KeyStatusEnum]) -> bool:
    """Ready, and (hosted) its provider's key works."""

    if model.status is not ModelStatusEnum.READY:
        return False
    return model.provider == LOCAL_PROVIDER or keys.get(model.provider) is KeyStatusEnum.READY


class UserLLMSettingsService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        runtime: RuntimeConfigPort,
        resolver: UserRoleResolver,
        picks: UserRolePicks,
        limiter: WriteRateLimiter = write_limiter,
    ) -> None:
        super().__init__(session)
        self._runtime = runtime
        self._resolver = resolver
        self._picks = picks
        self._limiter = limiter
        self._roles = UserLLMRoleSettingRepository(session=session)

    async def settings(self, user_id: str) -> UserLLMSettingsView:
        """The user's roles; while picks are off, the defaults alone."""

        if not self._runtime.current().llm_user_overrides_enabled:
            return await self._view(_no_picks())
        return await self._view(await self._picks.read(self.session, user_id))

    async def set_role(
        self,
        *,
        user_id: str,
        role: str,
        model_id: str | None,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> UserLLMSettingsView:
        """
        Pick a ready model for a role, or None: follow the global default.
        ``reasoning_effort``: one the model takes, or None (Auto); ignored
        (stored as None) without a model.
        """

        config = self._require()
        target = _role(role)
        self._limiter.check(user_id)
        if model_id is None:
            reasoning_effort = None
        else:
            resolved = await self._resolver.resolve(config=config, picks=None)
            model = resolved.catalog.get(model_id)
            if model is None:
                raise LLMModelNotFoundError()
            if model.status is not ModelStatusEnum.READY:
                raise LLMModelNotSelectableError(status=model.status.value)
            if self._resolver.disabled(
                model.provider, model.model
            ) or target not in self._resolver.roles(model.provider, model.model):
                raise LLMModelNotSelectableError(status="disabled")
            if reasoning_effort is not None:
                entry = self._resolver.capabilities(model.provider, model.model)
                if entry is None or not entry.accepts_reasoning_effort(reasoning_effort):
                    raise SettingValidationError(
                        key="reasoning_effort",
                        message=f"{model.model} doesn't take reasoning effort "
                        f"{reasoning_effort!r}.",
                    )
        picks = await self._picks.read(self.session, user_id)
        await self._roles.put(
            user_id=user_id,
            role=target.value,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
        )
        await self.session.commit()
        picks = picks | {target.value: model_id, effort_key(target.value): reasoning_effort}
        await self._picks.written(user_id, picks)
        return await self._view(picks)

    def _require(self) -> RuntimeConfig:
        config = self._runtime.current()
        if not config.llm_user_overrides_enabled:
            raise LLMUserSettingsDisabledError(setting=OVERRIDES_SETTING)
        return config

    async def _view(self, picks: RolePicks) -> UserLLMSettingsView:
        config = self._runtime.current()
        enabled = config.llm_user_overrides_enabled
        resolved = await self._resolver.resolve(config=config, picks=picks)

        def role_view(role: LLMRoleEnum) -> UserRoleView:
            global_role = config.llm_routing if role is LLMRoleEnum.ROUTING else config.llm_query
            pick = picks.get(role.value) if enabled else None
            effort = picks.get(effort_key(role.value)) if enabled and pick is not None else None
            return UserRoleView(
                effective=resolved.roles[role],
                default=resolved.defaults[role],
                default_is_latest=global_role.model == LATEST_MODEL,
                picked=resolved.catalog.get(pick) if pick is not None else None,
                picked_reasoning_effort=_effort(effort),
            )

        def provider_view(name: str, info: ProviderSpec) -> UserProviderView:
            key = resolved.keys.get(name, KeyStatusEnum.NONE) if info.needs_key else None
            usable = key is None or key is KeyStatusEnum.READY
            return UserProviderView(
                provider=name,
                label=info.label,
                usable=usable,
                unavailable_reason=None if usable else key,
                key_entry=info.key_entry,
                key_env=info.api_key_env,
                supports_latest=name != LOCAL_PROVIDER,
                hint=info.hint,
            )

        providers = tuple(
            provider_view(name, info) for name, info in self._resolver.providers.items()
        )
        ready = sorted(resolved.catalog.ready(), key=newest_first, reverse=True)
        models_by_provider = {
            provider.provider: tuple(
                PickableModel(
                    model=model,
                    is_latest=resolved.catalog.is_latest(model),
                    info=model_info(self._resolver, model),
                    selectable=not self._resolver.disabled(model.provider, model.model),
                )
                for model in ready
                if model.provider == provider.provider
                and pickable(model, resolved.keys)
                and self._resolver.roles(model.provider, model.model)
            )
            for provider in providers
            if enabled
        }
        return UserLLMSettingsView(
            overrides_enabled=enabled,
            planning=role_view(LLMRoleEnum.ROUTING),
            answer=role_view(LLMRoleEnum.QUERY),
            providers=providers,
            models_by_provider=models_by_provider,
        )


def _effort(value: str | None) -> ReasoningEffort | None:
    return value if value in REASONING_EFFORTS else None  # type: ignore[return-value]


def _role(name: str) -> LLMRoleEnum:
    try:
        return LLMRoleEnum(name)
    except ValueError:
        raise SettingValidationError(
            key="role", message=f"Unknown LLM role {name!r}: routing or query."
        ) from None
