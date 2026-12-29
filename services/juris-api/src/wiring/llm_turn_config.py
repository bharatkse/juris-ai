"""
The runtime config a turn is pinned to (AIOrchestrator's ``runtime_config``):
the global snapshot, with both LLM roles resolved to the concrete models the
turn runs with (application/services/user_llm_settings.py UserRoleResolver):
the signed-in user's own pick while llm.user_overrides_enabled, else the
global default (a model, or "latest": the provider's newest ready model),
else the local default model.

Read once at turn start, so a setting changed mid-turn applies from the next
turn. Background work the turn starts (memory extraction) copies the turn's
context, so it sees the same config and the same user. Never fails a turn:
when the user's picks can't be read the global default applies, and when
the roles can't be resolved at all a "latest" role runs on the local model.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from adapters.observability.logger import get_logger
from application.services.user_llm_settings import RolePicks, UserRolePicks, UserRoleResolver
from core.llm_models import LATEST_MODEL, LOCAL_PROVIDER
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.request_context import current_request_context

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from core.runtime_config import RuntimeConfig
    from wiring.runtime_settings import RuntimeSettingsService

log = get_logger(__name__)


def _without_latest(role: LLMRoleConfig, local_model: str) -> LLMRoleConfig:
    if role.model != LATEST_MODEL:
        return role
    return replace(role, provider=LOCAL_PROVIDER, model=local_model)


class UserTurnConfig:
    def __init__(
        self,
        *,
        runtime: RuntimeSettingsService,
        resolver: UserRoleResolver,
        picks: UserRolePicks,
        session_factory: Callable[[], AsyncSession],
    ) -> None:
        self._runtime = runtime
        self._resolver = resolver
        self._picks = picks
        self._session_factory = session_factory

    async def __call__(self) -> RuntimeConfig:
        config = await self._runtime.snapshot()
        context = current_request_context()
        user_id = context.user_id if context is not None else None
        picks: RolePicks | None = None
        if user_id is not None and config.llm_user_overrides_enabled:
            try:
                async with self._session_factory() as session:
                    picks = await self._picks.read(session, user_id)
            except Exception as exc:
                log.warning(
                    "A user's LLM picks could not be read; the turn uses the global defaults.",
                    extra={"operation": "llm_turn_config", "error_type": type(exc).__name__},
                )
        try:
            resolved = await self._resolver.resolve(config=config, picks=picks)
        except Exception as exc:
            log.warning(
                "The LLM roles could not be resolved; the global roles apply as set.",
                extra={"operation": "llm_turn_config", "error_type": type(exc).__name__},
            )
            return replace(
                config,
                llm_routing=self._resolver.with_default_effort(
                    _without_latest(config.llm_routing, config.local_model)
                ),
                llm_query=self._resolver.with_default_effort(
                    _without_latest(config.llm_query, config.local_model)
                ),
            )
        return replace(
            config,
            llm_routing=resolved.roles[LLMRoleEnum.ROUTING].config,
            llm_query=resolved.roles[LLMRoleEnum.QUERY].config,
        )
