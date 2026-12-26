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
from dataclasses import dataclass, field

from core.constants import ADMIN_USER_ROLE, DEFAULT_USER_ROLE, READER_USER_ROLE
from core.dto.inference import ReasoningEffort
from core.llm_models import LOCAL_PROVIDER
from core.llm_roles import LLMRoleConfig
from core.quota import QuotaLimit

_DEFAULT_QUOTA = QuotaLimit(daily_tokens=2_000_000, weekly_tokens=10_000_000)
_DEFAULT_QUOTA_LIMITS = {
    DEFAULT_USER_ROLE: _DEFAULT_QUOTA,
    READER_USER_ROLE: _DEFAULT_QUOTA,
    ADMIN_USER_ROLE: QuotaLimit(),
}


# The local model of a RuntimeConfig built without one: the provider spec's,
# set when config/llm.py is imported (core can't read config).
_default_local_model = "unconfigured"


def set_default_local_model(model: str) -> None:
    global _default_local_model
    _default_local_model = model


def _local_role(reasoning_effort: ReasoningEffort | None = None) -> LLMRoleConfig:
    return LLMRoleConfig(
        provider=LOCAL_PROVIDER, model=_default_local_model, reasoning_effort=reasoning_effort
    )


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """One consistent set of runtime behaviour settings."""

    rag_enabled: bool = True
    rag_min_rerank_score: float = 0.0
    rag_rerank_max_candidates: int = 8
    routing_provider: str = "default"
    routing_local_fallback_to_remote: bool = False
    local_base_url: str | None = None
    local_model: str = field(default_factory=lambda: _default_local_model)
    local_timeout_s: float = 300.0
    local_num_ctx: int = 32_768
    local_keep_alive: str | None = "30m"
    local_think: bool = False
    # None: the routing provider's own (LLM_PROVIDERS planner_timeout_s).
    planner_timeout_s: float | None = None
    # None: the longest turn_deadline_s of the turn's providers
    # (LLM_PROVIDERS, resolved in wiring/factories/executor.py).
    turn_deadline_s: float | None = None
    turn_answer_reserve_s: float = 15.0
    chat_provisional_stream: bool = False
    chat_turn_lifecycle: bool = False
    # LLM roles (core/llm_roles.py): the planner's primary model and the
    # agents' model. Defaults: both on the local model (no key needed).
    llm_routing: LLMRoleConfig = field(default_factory=lambda: _local_role("low"))
    llm_query: LLMRoleConfig = field(default_factory=_local_role)
    # Whether users' own model picks apply (core/llm_roles.py resolve_role).
    llm_user_overrides_enabled: bool = True
    # Token quotas (core/quota.py): per role, and per user over the role's.
    quota_limits: dict[str, QuotaLimit] = field(default_factory=lambda: dict(_DEFAULT_QUOTA_LIMITS))
    quota_user_overrides: dict[str, dict[str, int | None]] = field(default_factory=dict)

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
