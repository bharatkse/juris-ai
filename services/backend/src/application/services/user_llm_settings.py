"""
A user's own LLM settings (/me/settings/llm): their choice per LLM role
(user_llm_role_settings) and their own provider API keys
(llm_provider_settings rows they own), each behind an admin flag:
llm.user_overrides_enabled, llm.user_api_keys_enabled (403 while off).

- UserRoleResolver decides what a user's turn runs with, here (the
  effective config this API shows) and at turn start (wiring/llm_turn_config.py):
  their choice while overrides are on, its model is still allowed and a key
  for its provider is available to them; otherwise the global role, with
  the reason (core.llm_roles.resolve_user_role). It never fails a turn.
- Choices must name a catalog model with structured output (the planner and
  the agents only call generate_structured()) and, when set,
  llm.user_allowed_models, and a provider they have a key for.
- Keys go through LLMCredentialService with the user as owner and actor;
  deleting one returns the resulting effective config.
- Owns its transaction for role choices; the credential service owns its own.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from adapters.persistence.sqlalchemy.repositories.user_llm_role_setting import (
    UserLLMRoleSettingRepository,
)
from application.services.base import BaseService
from application.services.llm_credentials import LLMCredentialService, TransportKeyView
from application.services.system_settings import (
    LLMModelView,
    LLMProviderModelsView,
    WriteRateLimiter,
    write_limiter,
)
from config.model_catalog import ModelCapabilities, capabilities_for
from config.runtime_settings import spec_for
from core.credentials import ProviderProbeResult, UserKeyStatus
from core.enums import LLMProviderEnum
from core.exceptions.settings import (
    LLMUserSettingsDisabledError,
    SettingValidationError,
    SettingVersionConflictError,
)
from core.llm_roles import (
    EffectiveRole,
    LLMRoleConfig,
    LLMRoleEnum,
    RoleSourceEnum,
    resolve_user_role,
    user_model_allowed,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
    from config.runtime_settings import EffectiveSetting
    from core.runtime_config import RuntimeConfig

OVERRIDES_SETTING = "llm.user_overrides_enabled"
API_KEYS_SETTING = "llm.user_api_keys_enabled"

Catalog = dict[str, dict[str, ModelCapabilities]]


class UserKeyPort(Protocol):
    """Whether a user has their own key, and a global/env one backs it."""

    async def user_status(self, user_id: str, provider: LLMProviderEnum) -> UserKeyStatus: ...


class GlobalRolesPort(Protocol):
    """The global roles and where they came from (RuntimeSettingsService)."""

    def current(self) -> RuntimeConfig: ...

    def effective(self) -> dict[str, EffectiveSetting]: ...


def role_config(row: UserLLMRoleSetting) -> LLMRoleConfig:
    return LLMRoleConfig.from_value(
        {
            "provider": row.provider,
            "model": row.model,
            "temperature": row.temperature,
            "max_tokens": row.max_tokens,
            "reasoning_effort": row.reasoning_effort,
        }
    )


def global_role_sources(
    effective: Mapping[str, EffectiveSetting],
) -> dict[LLMRoleEnum, RoleSourceEnum]:
    """global: an admin's system_settings value; env: the env or code default."""

    return {
        role: RoleSourceEnum.GLOBAL
        if effective[f"llm.{role.value}"].source == "db"
        else RoleSourceEnum.ENV
        for role in LLMRoleEnum
    }


class UserRoleResolver:
    """What a user's turn runs with: shared by the turn config and this API."""

    def __init__(self, *, catalog: Catalog, keys: UserKeyPort) -> None:
        self._catalog = catalog
        self._keys = keys

    def model_allowed(self, config: RuntimeConfig, provider: str, model: str) -> bool:
        return user_model_allowed(
            config.llm_user_allowed_models,
            provider,
            model,
            in_catalog=lambda p, m: capabilities_for(self._catalog, p, m) is not None,
            structured_output=self._structured_output,
        )

    async def key_available(
        self,
        config: RuntimeConfig,
        user_id: str,
        provider: str,
        *,
        without_own_key: LLMProviderEnum | None = None,
    ) -> bool:
        """
        Whether the user's calls to ``provider`` find a key: their own while
        llm.user_api_keys_enabled (``without_own_key``: as if that one were
        deleted), else global, else env. Local needs none.
        """

        if provider == LLMProviderEnum.LOCAL.value:
            return True
        target = LLMProviderEnum(provider)
        status = await self._keys.user_status(user_id, target)
        own = (
            status.has_own_key
            and config.llm_user_api_keys_enabled
            and target is not without_own_key
        )
        return own or status.global_available

    async def resolve(
        self,
        *,
        user_id: str,
        config: RuntimeConfig,
        global_sources: Mapping[LLMRoleEnum, RoleSourceEnum],
        choices: Mapping[str, LLMRoleConfig],
        without_own_key: LLMProviderEnum | None = None,
    ) -> dict[LLMRoleEnum, EffectiveRole]:
        resolved = {}
        for role in LLMRoleEnum:
            global_role = EffectiveRole(
                config=config.llm_routing if role is LLMRoleEnum.ROUTING else config.llm_query,
                source=global_sources[role],
            )
            choice = choices.get(role.value)
            available = True
            if choice is not None and config.llm_user_overrides_enabled:
                available = await self.key_available(
                    config, user_id, choice.provider, without_own_key=without_own_key
                )
            resolved[role] = resolve_user_role(
                global_role=global_role,
                user_config=choice,
                overrides_enabled=config.llm_user_overrides_enabled,
                model_allowed=lambda p, m: self.model_allowed(config, p, m),
                key_available=_constant(available),
            )
        return resolved

    def models_for(self, config: RuntimeConfig) -> tuple[tuple[str, tuple[LLMModelView, ...]], ...]:
        """Per provider, the models a user may pick."""

        return tuple(
            (
                provider,
                tuple(
                    LLMModelView(
                        id=model,
                        reasoning=capabilities.reasoning,
                        supports_reasoning_effort=capabilities.supports_reasoning_effort,
                    )
                    for model, capabilities in models.items()
                    if self.model_allowed(config, provider, model)
                ),
            )
            for provider, models in self._catalog.items()
        )

    def _structured_output(self, provider: str, model: str) -> bool:
        capabilities = capabilities_for(self._catalog, provider, model)
        return capabilities is not None and capabilities.supports_structured_output


@dataclass(frozen=True, slots=True)
class UserRoleView:
    role: LLMRoleEnum
    effective: EffectiveRole
    # The user's saved choice (shown even while unused), and its version.
    choice: LLMRoleConfig | None
    version: int
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class UserLLMSettingsView:
    overrides_enabled: bool
    api_keys_enabled: bool
    roles: tuple[UserRoleView, ...]
    # Providers and the models the user may pick; configured: a key is
    # available to them (their own, global or env).
    providers: tuple[LLMProviderModelsView, ...]


class UserLLMSettingsService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        runtime: GlobalRolesPort,
        resolver: UserRoleResolver,
        credentials: LLMCredentialService,
        limiter: WriteRateLimiter = write_limiter,
    ) -> None:
        super().__init__(session)
        self._runtime = runtime
        self._resolver = resolver
        self._credentials = credentials
        self._limiter = limiter
        self._roles = UserLLMRoleSettingRepository(session=session)

    # -- roles ----------------------------------------------------------------

    async def settings(self, user_id: str) -> UserLLMSettingsView:
        self._require(OVERRIDES_SETTING)
        return await self._view(user_id)

    async def set_role(
        self, *, user_id: str, role: str, value: Mapping[str, Any], expected_version: int
    ) -> UserLLMSettingsView:
        config = self._require(OVERRIDES_SETTING)
        target = _role(role)
        key = f"llm.{target.value}"
        self._limiter.check(user_id)
        choice = LLMRoleConfig.from_value(spec_for(key).validate(dict(value)))
        if not self._resolver.model_allowed(config, choice.provider, choice.model):
            raise SettingValidationError(
                key=key, message=f"{key}: {choice.model!r} isn't available to choose."
            )
        if not await self._resolver.key_available(config, user_id, choice.provider):
            raise SettingValidationError(
                key=key,
                message=f"{key}: provider {choice.provider!r} has no API key available to you.",
            )
        stored = choice.to_value()
        version = await self._roles.write(
            user_id=user_id, role=target.value, values=stored, expected_version=expected_version
        )
        if version is None:
            await self._conflict(user_id, target, expected_version)
        await self.session.commit()
        return await self._view(user_id)

    async def delete_role(
        self, *, user_id: str, role: str, expected_version: int
    ) -> UserLLMSettingsView:
        """Drop the user's choice: the global role applies again."""

        self._require(OVERRIDES_SETTING)
        target = _role(role)
        self._limiter.check(user_id)
        if not await self._roles.remove(
            user_id=user_id, role=target.value, expected_version=expected_version
        ):
            await self._conflict(user_id, target, expected_version)
        await self.session.commit()
        return await self._view(user_id)

    # -- own keys ---------------------------------------------------------------

    def transport_key(self) -> TransportKeyView:
        self._require(API_KEYS_SETTING)
        return self._credentials.transport_key()

    async def providers(self, user_id: str) -> list[UserKeyStatus]:
        self._require(API_KEYS_SETTING)
        return await self._credentials.user_providers(user_id)

    async def set_key(
        self,
        *,
        user_id: str,
        provider: str,
        kid: str,
        ciphertext_b64: str,
        expected_version: int,
        request_id: str | None,
    ) -> UserKeyStatus:
        self._require(API_KEYS_SETTING)
        await self._credentials.set(
            provider=provider,
            kid=kid,
            ciphertext_b64=ciphertext_b64,
            expected_version=expected_version,
            owner_user_id=user_id,
            actor_user_id=user_id,
            request_id=request_id,
        )
        return await self._key_status(user_id, provider)

    async def delete_key(
        self, *, user_id: str, provider: str, expected_version: int, request_id: str | None
    ) -> UserLLMSettingsView:
        """
        Drop the user's own key; returns their effective config after it
        (a role that used the key may now fall back to the global one).
        """

        self._require(API_KEYS_SETTING)
        await self._credentials.delete(
            provider=provider,
            expected_version=expected_version,
            owner_user_id=user_id,
            actor_user_id=user_id,
            request_id=request_id,
        )
        return await self._view(user_id)

    async def test_key(self, *, user_id: str, provider: str) -> ProviderProbeResult:
        """Check the key the user's calls use (their own, else global or env)."""

        self._require(API_KEYS_SETTING)
        return await self._credentials.test(provider=provider, user_id=user_id, own_key=True)

    # -- internals -------------------------------------------------------------

    def _require(self, setting: str) -> RuntimeConfig:
        config = self._runtime.current()
        enabled = (
            config.llm_user_overrides_enabled
            if setting == OVERRIDES_SETTING
            else config.llm_user_api_keys_enabled
        )
        if not enabled:
            raise LLMUserSettingsDisabledError(setting=setting)
        return config

    async def _key_status(self, user_id: str, provider: str) -> UserKeyStatus:
        statuses = await self._credentials.user_providers(user_id)
        return next(status for status in statuses if status.provider.value == provider)

    async def _view(self, user_id: str) -> UserLLMSettingsView:
        config = self._runtime.current()
        rows = await self._roles.for_user(user_id)
        resolved = await self._resolver.resolve(
            user_id=user_id,
            config=config,
            global_sources=global_role_sources(self._runtime.effective()),
            choices={name: role_config(row) for name, row in rows.items()},
        )
        providers = []
        for provider, models in self._resolver.models_for(config):
            providers.append(
                LLMProviderModelsView(
                    provider=provider,
                    configured=await self._resolver.key_available(config, user_id, provider),
                    models=models,
                )
            )
        return UserLLMSettingsView(
            overrides_enabled=config.llm_user_overrides_enabled,
            api_keys_enabled=config.llm_user_api_keys_enabled,
            roles=tuple(
                UserRoleView(
                    role=role,
                    effective=resolved[role],
                    choice=role_config(rows[role.value]) if role.value in rows else None,
                    version=rows[role.value].version if role.value in rows else 0,
                    updated_at=rows[role.value].updated_at if role.value in rows else None,
                )
                for role in LLMRoleEnum
            ),
            providers=tuple(providers),
        )

    async def _conflict(self, user_id: str, role: LLMRoleEnum, expected_version: int) -> NoReturn:
        await self.session.rollback()
        rows = await self._roles.for_user(user_id)
        current = rows[role.value].version if role.value in rows else 0
        raise SettingVersionConflictError(
            key=f"llm.{role.value}", expected=expected_version, current=current
        )


def _constant(available: bool) -> Callable[[str], bool]:
    return lambda _provider: available


def _role(name: str) -> LLMRoleEnum:
    try:
        return LLMRoleEnum(name)
    except ValueError:
        raise SettingValidationError(
            key="role", message=f"Unknown LLM role {name!r}: routing or query."
        ) from None
