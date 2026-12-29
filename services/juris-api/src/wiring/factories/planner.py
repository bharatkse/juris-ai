"""
Runtime planner composition.

Creates the execution planner.

Responsibilities:

- Create the intent analyzer
- Create the LLM planner and its agent capability catalog
- Create the template registry
- Create the plan validator
- Assemble the planner

No business logic belongs in this module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from adapters.clients.llm.base import LLMClient
from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.planning.capabilities import AgentCapabilityCatalog
from agentic.planning.llm_planner import LLMPlanGenerator, PlannerRouting
from agentic.planning.planner import ExecutionPlanner
from agentic.planning.prompts.planning import PlanningPromptBuilder
from agentic.planning.templates import PlanTemplateRegistry
from agentic.planning.validator import ExecutionPlanValidator
from agentic.policy.agent_policy import DatabaseAgentPolicyProvider
from config.llm_providers import ProviderSpec
from config.settings import Settings, get_settings
from core.llm_models import LOCAL_PROVIDER
from core.llm_roles import LLMRoleEnum
from core.runtime_config import RuntimeConfig, current_runtime_config
from wiring.containers import ClientContainer, RegistryContainer
from wiring.factories.llm_resolver import RoleBoundLLMClient, RoleLLMResolver

log = get_logger(__name__)


def planner_timeout_s(config: RuntimeConfig, providers: Mapping[str, ProviderSpec]) -> float:
    """
    The planner call's bound this turn: the planner_timeout_s of the
    provider the routing role resolved to (after the user's own choice and
    any fallback to local). planner.timeout_s, when set explicitly (env
    PLANNER_TIMEOUT_S or the runtime setting), replaces local's only: it
    exists to tune the local model on its host, and a value meant for
    local once let a hosted reasoning model plan for 19 s of a 60 s turn
    (trace 8ea8df88, 2026-12-16).
    """

    provider = config.llm_routing.provider
    if config.planner_timeout_s is not None and provider == LOCAL_PROVIDER:
        return config.planner_timeout_s
    return providers[provider].planner_timeout_s


def warn_planner_timeout_override(settings: Settings) -> bool:
    """
    At startup: a WARNING when PLANNER_TIMEOUT_S replaces the local
    provider's planner_timeout_s, naming both values and that hosted
    providers keep their own. True when it logged.
    """

    explicit = settings.llm.PLANNER_TIMEOUT_S
    providers = settings.llm.LLM_PROVIDERS
    local = providers[LOCAL_PROVIDER].planner_timeout_s
    if explicit is None or explicit == local:
        return False
    log.warning(
        "PLANNER_TIMEOUT_S=%g replaces the local provider's planner timeout (%g s); "
        "hosted providers keep their own (%s).",
        explicit,
        local,
        ", ".join(
            f"{name} {info.planner_timeout_s:g} s"
            for name, info in providers.items()
            if name != LOCAL_PROVIDER
        ),
        extra={
            "operation": "planner_timeout_override",
            "planner_timeout_s": explicit,
            "local_planner_timeout_s": local,
        },
    )
    return True


def _routing_for(settings: Settings) -> Callable[[], PlannerRouting]:
    """
    The planner's mode per request, from the turn's runtime settings
    (routing.provider, routing.local_fallback_to_remote, planner.timeout_s,
    turn.answer_reserve_s, llm.local.*, llm.routing). The timeout is the
    routing role's resolved provider's (planner_timeout_s()).

    llm.routing picks the primary model (the RoleBoundLLMClient below);
    routing.provider and the fallback flag decide only failover. Local-only
    routing has no failover unless the fallback is on, and fits its prompt
    to the local model's budget. Failover is skipped when the failover
    client is the primary itself (same provider and model).
    """

    failover_provider = settings.llm.PLANNER_FAILOVER_PROVIDER
    providers = settings.llm.LLM_PROVIDERS
    failover_model = (
        settings.llm.default_model_for(failover_provider) if failover_provider else None
    )

    def routing() -> PlannerRouting:
        config = current_runtime_config()
        primary = config.llm_routing
        local_only = config.local_routing and not config.routing_local_fallback_to_remote
        same_as_primary = (primary.provider, primary.model) == (failover_provider, failover_model)
        return PlannerRouting(
            local_only=local_only,
            use_fallback=not local_only and not same_as_primary,
            timeout_seconds=planner_timeout_s(config, providers),
            answer_reserve_seconds=config.turn_answer_reserve_s,
            budget_model=primary.model if config.local_routing else None,
            base_url=config.local_base_url,
        )

    return routing


def _failover_client(*, clients: ClientContainer, settings: Settings) -> LLMClient | None:
    """PLANNER_FAILOVER_PROVIDER's client, or None when failover is off (bootstrap)."""

    if not settings.llm.PLANNER_FAILOVER_PROVIDER:
        return None
    provider = settings.llm.PLANNER_FAILOVER_PROVIDER
    return clients.llm_resolver.client_for(provider, settings.llm.default_model_for(provider))


def create_planner(
    *,
    clients: ClientContainer,
    registries: RegistryContainer,
) -> ExecutionPlanner:
    # The planner reads the same registries and agent_policies table as
    # the executor's AgentExecution (wiring/factories/executor.py), so the
    # agents and tools it plans with are the ones the runtime allows.
    settings = get_settings()
    max_steps = settings.agent_policy.PLAN_MAX_STEPS
    warn_planner_timeout_override(settings)

    capability_catalog = AgentCapabilityCatalog(
        agent_registry=registries.agent_registry,
        tool_registry=registries.tool_registry,
        agent_policy_provider=DatabaseAgentPolicyProvider(
            session_factory=session_factory,
        ),
    )

    return ExecutionPlanner(
        template_registry=PlanTemplateRegistry(),
        llm_planner=LLMPlanGenerator(
            # The llm.routing role's model (default: local first, so
            # planning costs no hosted quota, which the agents share; review
            # R18, measured 2026-09-30). The hosted provider is the failover when it is
            # down, slow past its provider's planner timeout, or errors;
            # PLANNER_FAILOVER_PROVIDER="" turns that off.
            # routing.provider=local (runtime settings) keeps planning on the
            # local model alone unless routing.local_fallback_to_remote;
            # read per request (_routing_for).
            llm_client=RoleBoundLLMClient(
                resolver=RoleLLMResolver(
                    resolver=clients.llm_resolver, catalog=settings.llm.LLM_MODEL_CATALOG
                ),
                role=LLMRoleEnum.ROUTING,
            ),
            fallback_llm_client=_failover_client(clients=clients, settings=settings),
            routing=_routing_for(settings),
            prompt_builder=PlanningPromptBuilder(
                max_steps=max_steps,
                history_max_messages=settings.llm.PLANNER_HISTORY_MAX_MESSAGES,
                history_assistant_chars=settings.llm.PLANNER_HISTORY_ASSISTANT_CHARS,
            ),
            capability_catalog=capability_catalog,
            circuit_failures=settings.llm.PLANNER_CIRCUIT_FAILURES,
            circuit_open_seconds=settings.llm.PLANNER_CIRCUIT_OPEN_S,
            unavailable_retry_after_seconds=settings.llm.PLANNER_UNAVAILABLE_RETRY_AFTER_S,
        ),
        validator=ExecutionPlanValidator(max_steps=max_steps),
    )
