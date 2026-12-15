"""
The runtime config a turn is pinned to (AIOrchestrator's ``runtime_config``):
the global snapshot, with the user's own LLM role choices merged in while
llm.user_overrides_enabled (application/services/user_llm_settings.py
UserRoleResolver: a choice that can't be used falls back to the global role).

Read once at turn start, so a setting changed mid-turn applies from the next
turn. Background work the turn starts (memory extraction) copies the turn's
context, so it sees the same config and the same user. Never fails a turn:
when the user's choices can't be read the global config applies.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.user_llm_role_setting import (
    UserLLMRoleSettingRepository,
)
from application.services.user_llm_settings import (
    UserRoleResolver,
    global_role_sources,
    role_config,
)
from core.llm_roles import LLMRoleEnum
from core.request_context import current_request_context

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from core.runtime_config import RuntimeConfig
    from wiring.runtime_settings import RuntimeSettingsService

log = get_logger(__name__)


class UserTurnConfig:
    def __init__(
        self,
        *,
        runtime: RuntimeSettingsService,
        resolver: UserRoleResolver,
        session_factory: Callable[[], AsyncSession],
    ) -> None:
        self._runtime = runtime
        self._resolver = resolver
        self._session_factory = session_factory

    async def __call__(self) -> RuntimeConfig:
        config = await self._runtime.snapshot()
        context = current_request_context()
        user_id = context.user_id if context is not None else None
        if user_id is None or not config.llm_user_overrides_enabled:
            return config
        try:
            async with self._session_factory() as session:
                rows = await UserLLMRoleSettingRepository(session=session).for_user(user_id)
            if not rows:
                return config
            roles = await self._resolver.resolve(
                user_id=user_id,
                config=config,
                global_sources=global_role_sources(self._runtime.effective()),
                choices={name: role_config(row) for name, row in rows.items()},
            )
        except Exception as exc:
            log.warning(
                "A user's LLM settings could not be read; the turn uses the global ones.",
                extra={"operation": "llm_turn_config", "error_type": type(exc).__name__},
            )
            return config
        return replace(
            config,
            llm_routing=roles[LLMRoleEnum.ROUTING].config,
            llm_query=roles[LLMRoleEnum.QUERY].config,
        )
