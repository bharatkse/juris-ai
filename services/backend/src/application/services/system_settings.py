"""
Admin runtime settings (system_settings): list, change, reset, and test
the local LLM connection.

Owns its transaction: the value, its audit row and the change
notification commit together, then RuntimeSettingsService re-reads so this
worker applies the change at once (other workers on NOTIFY or their TTL).
Every write is validated against the registry, including the cross-key
rules, before anything is stored; secrets are masked in responses, logs
and audit rows. Authorization (the manage_settings permission) is checked
by the API dependency before this service is reached.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from adapters.clients.llm.local import OllamaProbeResult, probe_ollama
from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.system_setting import SystemSettingRepository
from adapters.persistence.sqlalchemy.repositories.user import UserRepository
from application.services.base import BaseService
from config.runtime_settings import (
    QUOTA_LIMITS_KEY,
    QUOTA_OVERRIDES_KEY,
    REGISTRY,
    EffectiveSetting,
    mask,
    spec_for,
    validate_combination,
)
from core.credentials import CredentialStatus
from core.enums import LLMProviderEnum
from core.exceptions.settings import (
    SettingLockedError,
    SettingValidationError,
    SettingVersionConflictError,
    SettingWriteRateLimitedError,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from config.settings import Settings
    from core.runtime_config import RuntimeConfig

logger = get_logger(__name__)

# Writes one admin may make per window (process-local; see docs).
WRITE_LIMIT = 20
WRITE_WINDOW_SECONDS = 60.0


class RuntimeSettingsPort(Protocol):
    """What this service needs from wiring's RuntimeSettingsService."""

    @property
    def settings(self) -> Settings: ...

    @property
    def locked_keys(self) -> frozenset[str]: ...

    def effective(self) -> dict[str, EffectiveSetting]: ...

    def current(self) -> RuntimeConfig: ...

    async def refresh(self) -> RuntimeConfig: ...


class CredentialStatusPort(Protocol):
    """Whether a provider has an API key (EncryptedCredentialStore)."""

    async def status(self, provider: LLMProviderEnum) -> CredentialStatus: ...


# The LLM role settings (core/llm_roles.py), as GET /admin/settings/llm shows them.
LLM_ROUTING_KEY = "llm.routing"
LLM_QUERY_KEY = "llm.query"


@dataclass(frozen=True, slots=True)
class SettingView:
    key: str
    value: Any
    default_value: Any
    value_type: str
    description: str
    source: str
    requires_restart: bool
    locked: bool
    version: int
    is_secret: bool
    choices: tuple[str, ...]
    minimum: float | None
    maximum: float | None
    updated_by: str | None
    updated_at: datetime | None


class WriteRateLimiter:
    """Sliding-window count of settings writes (or key tests) per user."""

    def __init__(
        self, *, limit: int, window_seconds: float, what: str = "settings changes"
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        # For the 429 message: "Too many <what>."
        self._what = what
        self._writes: dict[str, deque[float]] = defaultdict(deque)

    def check(self, user_id: str, *, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        writes = self._writes[user_id]
        while writes and now - writes[0] >= self._window:
            writes.popleft()
        if len(writes) >= self._limit:
            raise SettingWriteRateLimitedError(
                retry_after_seconds=max(1, int(self._window - (now - writes[0])) + 1),
                what=self._what,
            )
        writes.append(now)


write_limiter = WriteRateLimiter(limit=WRITE_LIMIT, window_seconds=WRITE_WINDOW_SECONDS)


@dataclass(frozen=True, slots=True)
class SettingChange:
    value: Any
    # The version last read; a write against any other is a 409.
    expected_version: int


@dataclass(frozen=True, slots=True)
class LLMModelView:
    id: str
    reasoning: bool
    supports_reasoning_effort: bool


@dataclass(frozen=True, slots=True)
class LLMProviderModelsView:
    """A provider a role may name: its catalog models, and whether it has a key."""

    provider: str
    # Local takes no key: always configured.
    configured: bool
    models: tuple[LLMModelView, ...]


@dataclass(frozen=True, slots=True)
class LLMSettingsView:
    routing: SettingView
    query: SettingView
    providers: tuple[LLMProviderModelsView, ...]


@dataclass(frozen=True, slots=True)
class _Recorded:
    key: str
    old: Any
    new: Any
    action: str


class SystemSettingsService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        runtime: RuntimeSettingsPort,
        credentials: CredentialStatusPort | None = None,
        limiter: WriteRateLimiter = write_limiter,
    ) -> None:
        super().__init__(session)
        self._runtime = runtime
        # None: an LLM role may name any provider (no key check).
        self._credentials = credentials
        self._repository = SystemSettingRepository(session=session)
        self._limiter = limiter

    # -- reads ---------------------------------------------------------------

    def list(self) -> list[SettingView]:
        effective = self._runtime.effective()
        return [_view(effective[key]) for key in REGISTRY]

    def get(self, key: str) -> SettingView:
        spec_for(key)
        return _view(self._runtime.effective()[key])

    # -- writes --------------------------------------------------------------

    async def update(
        self,
        *,
        key: str,
        value: Any,
        expected_version: int,
        user_id: str,
        request_id: str | None,
    ) -> SettingView:
        (view,) = await self.update_many(
            changes={key: SettingChange(value=value, expected_version=expected_version)},
            user_id=user_id,
            request_id=request_id,
        )
        return view

    async def update_many(
        self,
        *,
        changes: Mapping[str, SettingChange],
        user_id: str,
        request_id: str | None,
    ) -> tuple[SettingView, ...]:
        """
        Write several keys in one transaction: each validated and
        version-checked, the combination validated together, each audited;
        all or nothing.
        """

        specs = {key: spec_for(key) for key in changes}
        for key in changes:
            if key in self._runtime.locked_keys:
                raise SettingLockedError(key=key)
        self._limiter.check(user_id)

        new_values = {key: specs[key].validate(change.value) for key, change in changes.items()}
        if QUOTA_OVERRIDES_KEY in new_values:
            await self._check_override_users(new_values[QUOTA_OVERRIDES_KEY])
        await self._runtime.refresh()
        effective = self._runtime.effective()
        await self._check_role_keys(new_values, effective)
        values = {name: setting.value for name, setting in effective.items()}
        values.update(new_values)
        validate_combination(values, settings=self._runtime.settings)

        for key, change in changes.items():
            spec = specs[key]
            version = await self._repository.write(
                key=key,
                value=new_values[key],
                value_type=spec.value_type,
                description=spec.description,
                is_secret=spec.is_secret,
                expected_version=change.expected_version,
                updated_by=user_id,
            )
            if version is None:
                await self.session.rollback()
                raise SettingVersionConflictError(
                    key=key, expected=change.expected_version, current=effective[key].version
                )

        await self._record(
            changes=tuple(
                _Recorded(
                    key=key,
                    old=effective[key].value if effective[key].source == "db" else None,
                    new=new_values[key],
                    action="set",
                )
                for key in changes
            ),
            user_id=user_id,
            request_id=request_id,
        )
        effective = self._runtime.effective()
        return tuple(_view(effective[key]) for key in changes)

    async def _check_role_keys(
        self, new_values: Mapping[str, Any], effective: Mapping[str, EffectiveSetting]
    ) -> None:
        """
        An LLM role moved to a hosted provider needs that provider's API key
        (stored or env). A role that stays on its provider isn't checked, so
        its other fields can still be changed while the key is being fixed.
        """

        if self._credentials is None:
            return
        for key, value in new_values.items():
            if spec_for(key).value_type != "llm_role":
                continue
            provider = value["provider"]
            if provider == LLMProviderEnum.LOCAL.value:
                continue
            if provider == effective[key].value["provider"]:
                continue
            status = await self._credentials.status(LLMProviderEnum(provider))
            if not status.configured:
                raise SettingValidationError(
                    key=key,
                    message=(
                        f"{key}: provider {provider!r} has no API key. "
                        "Set one under Provider keys first."
                    ),
                )

    async def _check_override_users(self, overrides: Mapping[str, Any]) -> None:
        """Every user a quota override names must exist (PATCH or PUT /quota)."""

        known = await UserRepository(session=self.session).get_many(list(overrides))
        unknown = sorted(set(overrides) - set(known))
        if unknown:
            raise SettingValidationError(
                key=QUOTA_OVERRIDES_KEY,
                message=f"{QUOTA_OVERRIDES_KEY} names unknown user(s): {', '.join(unknown)}.",
            )

    async def reset(
        self,
        *,
        key: str,
        expected_version: int,
        user_id: str,
        request_id: str | None,
    ) -> SettingView:
        """Delete the stored value, so the env/default value applies again."""

        spec_for(key)
        if key in self._runtime.locked_keys:
            raise SettingLockedError(key=key)
        self._limiter.check(user_id)

        await self._runtime.refresh()
        effective = self._runtime.effective()
        current = effective[key]
        if current.source != "db":
            return _view(current)

        values = {name: setting.value for name, setting in effective.items()}
        values[key] = current.bootstrap_value
        validate_combination(values, settings=self._runtime.settings)

        if not await self._repository.remove(key=key, expected_version=expected_version):
            await self.session.rollback()
            raise SettingVersionConflictError(
                key=key, expected=expected_version, current=current.version
            )

        await self._record(
            changes=(_Recorded(key=key, old=current.value, new=None, action="reset"),),
            user_id=user_id,
            request_id=request_id,
        )
        return _view(self._runtime.effective()[key])

    async def _record(
        self,
        *,
        changes: tuple[_Recorded, ...],
        user_id: str,
        request_id: str | None,
    ) -> None:
        """Audit and announce the written keys, then commit them together."""

        for change in changes:
            spec = spec_for(change.key)
            await self._repository.add_audit(
                key=change.key,
                old_value=mask(spec, change.old),
                new_value=mask(spec, change.new),
                changed_by=user_id,
                request_id=request_id,
            )
            await self._repository.notify_changed(key=change.key)
        await self.session.commit()
        await self._runtime.refresh()

        for change in changes:
            spec = spec_for(change.key)
            logger.info(
                "Runtime setting changed.",
                extra={
                    "operation": "system_setting_write",
                    "action": change.action,
                    "key": change.key,
                    "old_value": mask(spec, change.old),
                    "new_value": mask(spec, change.new),
                    "changed_by": user_id,
                    "request_id": request_id,
                    "requires_restart": spec.requires_restart,
                },
            )

    # -- token quotas ----------------------------------------------------------

    def quota(self) -> tuple[SettingView, SettingView]:
        """quota.limits and quota.user_overrides, as GET /admin/settings/quota shows them."""

        return self.get(QUOTA_LIMITS_KEY), self.get(QUOTA_OVERRIDES_KEY)

    async def update_quota(
        self,
        *,
        limits: Any,
        limits_version: int,
        user_overrides: Any,
        user_overrides_version: int,
        user_id: str,
        request_id: str | None,
    ) -> tuple[SettingView, SettingView]:
        """Write the role limits and the per-user overrides together."""

        limits_view, overrides_view = await self.update_many(
            changes={
                QUOTA_LIMITS_KEY: SettingChange(value=limits, expected_version=limits_version),
                QUOTA_OVERRIDES_KEY: SettingChange(
                    value=user_overrides, expected_version=user_overrides_version
                ),
            },
            user_id=user_id,
            request_id=request_id,
        )
        return limits_view, overrides_view

    # -- LLM roles ---------------------------------------------------------------

    async def llm(self) -> LLMSettingsView:
        """Both LLM roles, and the providers and models they may name."""

        catalog = self._runtime.settings.llm.LLM_MODEL_CATALOG
        providers = []
        for provider, models in catalog.items():
            configured = True
            if provider != LLMProviderEnum.LOCAL.value and self._credentials is not None:
                status = await self._credentials.status(LLMProviderEnum(provider))
                configured = status.configured
            providers.append(
                LLMProviderModelsView(
                    provider=provider,
                    configured=configured,
                    models=tuple(
                        LLMModelView(
                            id=model,
                            reasoning=capabilities.reasoning,
                            supports_reasoning_effort=capabilities.supports_reasoning_effort,
                        )
                        for model, capabilities in models.items()
                        if capabilities.supports_structured_output
                    ),
                )
            )
        return LLMSettingsView(
            routing=self.get(LLM_ROUTING_KEY),
            query=self.get(LLM_QUERY_KEY),
            providers=tuple(providers),
        )

    async def update_llm(
        self,
        *,
        changes: Mapping[str, SettingChange],
        user_id: str,
        request_id: str | None,
    ) -> LLMSettingsView:
        """Write one or both LLM roles in one transaction (llm.routing, llm.query)."""

        if not changes:
            raise SettingValidationError(
                key=LLM_QUERY_KEY, message="Send llm.routing, llm.query or both."
            )
        await self.update_many(changes=changes, user_id=user_id, request_id=request_id)
        return await self.llm()

    # -- local LLM check -----------------------------------------------------

    async def test_local_llm(
        self,
        *,
        base_url: str | None,
        model: str | None,
        timeout_seconds: float = 5.0,
    ) -> OllamaProbeResult:
        """Probe an Ollama URL and model without saving anything."""

        config = self._runtime.current()
        url = spec_for("llm.local.base_url").validate(base_url or config.local_base_url)
        name = spec_for("llm.local.model").validate(model or config.local_model)
        return await probe_ollama(base_url=url, model=name, timeout_seconds=timeout_seconds)


def _view(setting: EffectiveSetting) -> SettingView:
    spec = setting.spec
    return SettingView(
        key=spec.key,
        value=mask(spec, setting.value),
        default_value=mask(spec, setting.bootstrap_value),
        value_type=spec.value_type,
        description=spec.description,
        source=setting.source,
        requires_restart=spec.requires_restart,
        locked=setting.locked,
        version=setting.version,
        is_secret=spec.is_secret,
        choices=spec.choices,
        minimum=spec.minimum,
        maximum=spec.maximum,
        updated_by=setting.updated_by,
        updated_at=setting.updated_at,
    )
