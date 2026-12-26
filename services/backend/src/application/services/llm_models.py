"""
The global LLM models and providers (/settings/llm, manage_settings;
temporarily every signed-in user, SETTINGS_OPEN_TO_ALL_USERS):

- each provider with its shared key state (LLMCredentialService), its last
  model-list sync, and every model it offers, with status and which is the
  provider's "latest";
- the shared keys (set, remove, test: LLMCredentialService);
- "Refresh models" (a sync now, checks after) and "Re-check" a model
  (LLMModelSyncService);
- the global role defaults (llm.routing, llm.query): a provider and a model
  or "latest", written through SystemSettingsService (versioned, audited).
  Refused (422): "latest" for local, or a fixed hosted model that isn't
  ready. The configured local default model is always allowed.

Owns its transaction (the re-check request); the rest is delegated.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from adapters.persistence.sqlalchemy.repositories.llm_provider_model import (
    LLMProviderModelRepository,
    catalog_model,
)
from adapters.persistence.sqlalchemy.repositories.llm_provider_sync_state import (
    LLMProviderSyncStateRepository,
)
from application.services.base import BaseService
from application.services.llm_credentials import (
    KeyTestResult,
    LLMCredentialService,
    ProviderView,
    TransportKeyView,
)
from application.services.llm_model_sync import SyncResult
from application.services.system_settings import (
    LLM_QUERY_KEY,
    LLM_ROUTING_KEY,
    SettingView,
    SystemSettingsService,
    WriteRateLimiter,
    write_limiter,
)
from application.services.user_llm_settings import UserRoleResolver
from config.llm_providers import ProviderSpec
from core.exceptions.credentials import (
    LLMModelNotFoundError,
    LLMModelNotSelectableError,
    LLMProviderInvalidError,
)
from core.exceptions.settings import SettingValidationError
from core.llm_models import (
    LATEST_MODEL,
    LOCAL_PROVIDER,
    CatalogModel,
    ModelCatalog,
    ModelStatusEnum,
)
from core.llm_roles import EffectiveRole, LLMRoleEnum

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
    from adapters.security.credential_crypto import TransportEnvelope
    from core.runtime_config import RuntimeConfig

_ROLE_KEYS = {LLMRoleEnum.ROUTING: LLM_ROUTING_KEY, LLMRoleEnum.QUERY: LLM_QUERY_KEY}


class SyncPort(Protocol):
    async def refresh(self, provider: str) -> SyncResult: ...

    def start(self, provider: str, *, sync: bool = True) -> None: ...


class RuntimeConfigPort(Protocol):
    def current(self) -> RuntimeConfig: ...


@dataclass(frozen=True, slots=True)
class ProviderModelView:
    model: CatalogModel
    status_detail: str | None
    checked_at: datetime | None
    is_latest: bool
    # The catalog's name for it (None: its id), and the roles it may serve.
    label: str | None = None
    roles: tuple[LLMRoleEnum, ...] = tuple(LLMRoleEnum)


@dataclass(frozen=True, slots=True)
class ProviderModelsView:
    provider: ProviderView
    models: tuple[ProviderModelView, ...]
    last_synced_at: datetime | None
    last_sync_error: str | None


@dataclass(frozen=True, slots=True)
class DefaultView:
    setting: SettingView
    # What the default resolves to now (no user's pick).
    effective: EffectiveRole


@dataclass(frozen=True, slots=True)
class DefaultsView:
    routing: DefaultView
    query: DefaultView


class LLMModelsService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        credentials: LLMCredentialService,
        sync: SyncPort,
        settings: SystemSettingsService,
        resolver: UserRoleResolver,
        runtime: RuntimeConfigPort,
        providers: Mapping[str, ProviderSpec],
        limiter: WriteRateLimiter = write_limiter,
    ) -> None:
        super().__init__(session)
        self._credentials = credentials
        self._sync = sync
        self._settings = settings
        self._resolver = resolver
        self._runtime = runtime
        self._providers = providers
        self._limiter = limiter
        self._models = LLMProviderModelRepository(session=session)
        self._sync_state = LLMProviderSyncStateRepository(session=session)

    # -- providers ------------------------------------------------------------------

    async def providers(self) -> list[ProviderModelsView]:
        rows = await self._models.list_all()
        catalog = ModelCatalog.of(catalog_model(row) for row in rows)
        states = await self._sync_state.list_all()

        def model_view(row: LLMProviderModel) -> ProviderModelView:
            model = catalog_model(row)
            entry = self._resolver.capabilities(model.provider, model.model)
            return ProviderModelView(
                model=model,
                status_detail=row.status_detail,
                checked_at=row.checked_at,
                is_latest=catalog.is_latest(model),
                label=entry.label if entry is not None else None,
                roles=self._resolver.roles(model.provider, model.model),
            )

        views = []
        for provider in await self._credentials.providers():
            state = states.get(provider.provider)
            views.append(
                ProviderModelsView(
                    provider=provider,
                    models=tuple(
                        model_view(row) for row in rows if row.provider == provider.provider
                    ),
                    last_synced_at=state.last_synced_at if state is not None else None,
                    last_sync_error=state.last_sync_error if state is not None else None,
                )
            )
        return views

    async def provider(self, name: str) -> ProviderModelsView:
        for view in await self.providers():
            if view.provider.provider == name:
                return view
        raise LLMProviderInvalidError(provider=name)

    async def refresh_models(self, *, provider: str, user_id: str) -> ProviderModelsView:
        """Sync the provider's model list now; its new models are checked after."""

        self._known(provider)
        self._limiter.check(user_id)
        await self._sync.refresh(provider)
        return await self.provider(provider)

    async def recheck(self, *, model_id: str, user_id: str) -> ProviderModelsView:
        """Check a model again (not a retired one), in the background."""

        self._limiter.check(user_id)
        row = await self._models.get(model_id)
        if row is None or row.status == ModelStatusEnum.RETIRED:
            raise LLMModelNotFoundError()
        provider = row.provider
        await self._models.request_check(model_id)
        await self._models.notify_changed(provider=provider)
        await self.session.commit()
        self._sync.start(provider, sync=False)
        return await self.provider(provider)

    # -- keys (delegated) -------------------------------------------------------------

    def transport_key(self) -> TransportKeyView:
        return self._credentials.transport_key()

    async def set_key(
        self,
        *,
        provider: str,
        envelope: TransportEnvelope,
        actor_user_id: str,
        request_id: str | None,
    ) -> ProviderModelsView:
        await self._credentials.set(
            provider=provider,
            envelope=envelope,
            actor_user_id=actor_user_id,
            request_id=request_id,
        )
        return await self.provider(provider)

    async def remove_key(
        self, *, provider: str, actor_user_id: str, request_id: str | None
    ) -> ProviderModelsView:
        await self._credentials.delete(
            provider=provider, actor_user_id=actor_user_id, request_id=request_id
        )
        return await self.provider(provider)

    async def test_key(self, *, provider: str, user_id: str) -> KeyTestResult:
        return await self._credentials.test(provider=provider, user_id=user_id)

    # -- global defaults --------------------------------------------------------------

    async def defaults(self) -> DefaultsView:
        resolved = await self._resolver.resolve(config=self._runtime.current(), picks=None)
        return DefaultsView(
            routing=DefaultView(
                setting=self._settings.get(LLM_ROUTING_KEY),
                effective=resolved.defaults[LLMRoleEnum.ROUTING],
            ),
            query=DefaultView(
                setting=self._settings.get(LLM_QUERY_KEY),
                effective=resolved.defaults[LLMRoleEnum.QUERY],
            ),
        )

    async def set_default(
        self,
        *,
        role: str,
        provider: str,
        model: str,
        user_id: str,
        request_id: str | None,
    ) -> DefaultsView:
        """A role's global default: a ready model, or "latest" (hosted only)."""

        target = _role(role)
        key = _ROLE_KEYS[target]
        self._known(provider)
        await self._check_default(key=key, role=target, provider=provider, model=model)
        current = self._settings.get(key)
        await self._settings.update(
            key=key,
            value={**current.value, "provider": provider, "model": model},
            expected_version=current.version,
            user_id=user_id,
            request_id=request_id,
        )
        return await self.defaults()

    async def _check_default(
        self, *, key: str, role: LLMRoleEnum, provider: str, model: str
    ) -> None:
        if model == LATEST_MODEL:
            if provider == LOCAL_PROVIDER:
                raise SettingValidationError(
                    key=key,
                    message=f'{key}: "latest" isn\'t available for local models: pick one.',
                )
            return
        if provider == LOCAL_PROVIDER and model == self._runtime.current().local_model:
            return
        if role not in self._resolver.roles(provider, model):
            raise LLMModelNotSelectableError(status="disabled")
        row = next(
            (row for row in await self._models.list_for(provider) if row.model == model), None
        )
        if row is None or row.status != ModelStatusEnum.READY:
            raise LLMModelNotSelectableError(status=row.status if row is not None else "unknown")

    def _known(self, provider: str) -> None:
        if provider not in self._providers:
            raise LLMProviderInvalidError(provider=provider)


def _role(name: str) -> LLMRoleEnum:
    try:
        return LLMRoleEnum(name)
    except ValueError:
        raise SettingValidationError(
            key="role", message=f"Unknown LLM role {name!r}: routing or query."
        ) from None
