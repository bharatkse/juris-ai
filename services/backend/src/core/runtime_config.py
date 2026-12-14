"""
The runtime configuration a request runs under.

RuntimeSettingsService (wiring/runtime_settings.py) owns the values: the
system_settings table over env over code defaults. It installs a provider
here at startup, and AIOrchestrator pins one snapshot per turn
(``runtime_config_scope``), so a setting changed mid-turn never produces
a half-applied mode. Feature code reads ``current_runtime_config()`` --
or a callable wiring injected that does -- and never env or the DB.

Types only, plus the ContextVar carrier (like core.deadline). With no
provider installed (unit tests building components directly), the
defaults below apply, which are the behaviour before these settings
existed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from core.llm_roles import LLMRoleConfig


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """One consistent set of runtime behaviour settings."""

    rag_enabled: bool = True
    rag_min_rerank_score: float = 0.0
    rag_rerank_max_candidates: int = 8
    routing_provider: str = "default"
    routing_local_fallback_to_remote: bool = False
    local_base_url: str | None = None
    local_model: str = "qwen3:8b"
    local_timeout_s: float = 300.0
    local_num_ctx: int = 32_768
    local_keep_alive: str | None = "30m"
    local_think: bool = False
    planner_timeout_s: float = 8.0
    turn_deadline_s: float = 60.0
    turn_answer_reserve_s: float = 15.0
    chat_provisional_stream: bool = False
    chat_turn_lifecycle: bool = False
    # LLM roles (core/llm_roles.py): the planner's primary model and the
    # agents' model. Defaults: the behaviour before roles existed.
    llm_routing: LLMRoleConfig = LLMRoleConfig(
        provider="local", model="qwen3:8b", reasoning_effort="low"
    )
    llm_query: LLMRoleConfig = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")

    @property
    def local_routing(self) -> bool:
        return self.routing_provider == "local"


_turn_config: ContextVar[RuntimeConfig | None] = ContextVar("runtime_config", default=None)
_provider: Callable[[], RuntimeConfig] | None = None


def install_runtime_config_provider(provider: Callable[[], RuntimeConfig] | None) -> None:
    """Set (or, with None, clear) where current config comes from outside a turn."""

    global _provider
    _provider = provider


def current_runtime_config() -> RuntimeConfig:
    """The turn's pinned config, else the installed provider's, else defaults."""

    pinned = _turn_config.get()
    if pinned is not None:
        return pinned
    if _provider is not None:
        return _provider()
    return RuntimeConfig()


@contextmanager
def runtime_config_scope(config: RuntimeConfig) -> Iterator[RuntimeConfig]:
    """Pin ``config`` for everything run inside (tasks copy the context)."""

    token = _turn_config.set(config)
    try:
        yield config
    finally:
        _turn_config.reset(token)
