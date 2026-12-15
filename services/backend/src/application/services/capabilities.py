"""
What this deployment can do for the current user, for the web client to
gate its UI (GET /capabilities). Read-only, no secrets: the effective
runtime settings and the user's own manage_settings permission.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from core.enums import ActionTypeEnum

if TYPE_CHECKING:
    from application.authorization.service import AuthorizationService
    from application.services.system_settings import RuntimeSettingsPort
    from core.runtime_config import RuntimeConfig


class RagStatusPort(Protocol):
    def status(self, config: RuntimeConfig) -> str: ...


@dataclass(frozen=True, slots=True)
class Capabilities:
    # enabled | initializing | unavailable | disabled
    rag: str
    routing_provider: str
    # The provider of the llm.query role, which writes the answers
    # (local | groq | xai; core/llm_roles.py).
    answer_provider: str
    # Saved memory needs embeddings, so it follows rag.enabled.
    memory: bool
    can_manage_settings: bool


class CapabilitiesService:
    def __init__(
        self,
        *,
        runtime: RuntimeSettingsPort,
        rag: RagStatusPort,
        authorization: AuthorizationService,
    ) -> None:
        self._runtime = runtime
        self._rag = rag
        self._authorization = authorization

    async def for_user(self, *, user_id: str) -> Capabilities:
        config = self._runtime.current()
        return Capabilities(
            rag=self._rag.status(config),
            routing_provider=config.routing_provider,
            answer_provider=config.llm_query.provider,
            memory=config.rag_enabled,
            can_manage_settings=await self._authorization.has_permission(
                user_id=user_id, permission=ActionTypeEnum.MANAGE_SETTINGS
            ),
        )
