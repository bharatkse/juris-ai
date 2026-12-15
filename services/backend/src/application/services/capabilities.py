"""
What this deployment can do for the current user, for the web client to
gate its UI (GET /capabilities). Read-only, no secrets: the effective
runtime settings (incl. whether users may choose their own models and
keys), whether API keys can be stored at all, and whether the user may
manage settings (SettingsAccessPolicy).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from application.authorization.settings_access import SettingsAccessPolicy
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
    # The web client shows every admin section on this one field, never on
    # a role name (SettingsAccessPolicy; temporarily true for every user).
    can_manage_settings: bool
    # Whether users may choose their own model per LLM role
    # (llm.user_overrides_enabled) and bring their own provider API keys
    # (llm.user_api_keys_enabled): the web client shows those settings only then.
    llm_user_overrides: bool
    llm_user_api_keys: bool
    # API keys can be saved here: the storage master key and the browser
    # transport key are both configured.
    llm_key_storage_configured: bool


class CapabilitiesService:
    def __init__(
        self,
        *,
        runtime: RuntimeSettingsPort,
        rag: RagStatusPort,
        settings_access: SettingsAccessPolicy,
        key_storage_configured: bool,
    ) -> None:
        self._runtime = runtime
        self._rag = rag
        self._settings_access = settings_access
        self._key_storage_configured = key_storage_configured

    async def for_user(self, *, user_id: str) -> Capabilities:
        config = self._runtime.current()
        return Capabilities(
            rag=self._rag.status(config),
            routing_provider=config.routing_provider,
            answer_provider=config.llm_query.provider,
            memory=config.rag_enabled,
            can_manage_settings=await self._settings_access.can_manage(user_id=user_id),
            llm_user_overrides=config.llm_user_overrides_enabled,
            llm_user_api_keys=config.llm_user_api_keys_enabled,
            llm_key_storage_configured=self._key_storage_configured,
        )
