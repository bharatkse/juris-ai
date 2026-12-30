"""
What this deployment can do for the current user, for the web client to
gate its UI (GET /capabilities). Read-only, no secrets: the effective
runtime settings (incl. whether users may choose their own models and
keys), whether API keys can be stored at all, and whether the user may
manage settings (the access policy).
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


class PurgePort(Protocol):
    async def promised_days(self) -> int | None: ...


@dataclass(frozen=True, slots=True)
class Capabilities:
    # enabled | initializing | unavailable | disabled
    rag: str
    routing_provider: str
    # The provider of the llm.query role, which writes the answers
    # (an id in config/llm_providers.yaml; core/llm_roles.py).
    answer_provider: str
    # Saved memory needs embeddings, so it follows rag.enabled.
    memory: bool
    # The web client shows every admin section on this one field, never on
    # a role name.
    can_manage_settings: bool
    # Whether users may choose their own models (llm.user_overrides_enabled):
    # the web client shows Settings, Models only then.
    llm_user_overrides: bool
    # Days after which a deleted conversation is deleted for good. None: not
    # promised (off, or not confirmed on this database).
    conversation_purge_days: int | None


class CapabilitiesService:
    def __init__(
        self,
        *,
        runtime: RuntimeSettingsPort,
        rag: RagStatusPort,
        authorization: AuthorizationService,
        purge: PurgePort,
    ) -> None:
        self._runtime = runtime
        self._rag = rag
        self._authorization = authorization
        self._purge = purge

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
            llm_user_overrides=config.llm_user_overrides_enabled,
            conversation_purge_days=await self._purge.promised_days(),
        )
