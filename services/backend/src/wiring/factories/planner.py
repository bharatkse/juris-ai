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

from adapters.clients.llm.base import LLMClient
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.planning.capabilities import AgentCapabilityCatalog
from agentic.planning.llm_planner import LLMPlanGenerator, PlannerRouting
from agentic.planning.planner import ExecutionPlanner
from agentic.planning.prompts.planning import PlanningPromptBuilder
from agentic.planning.templates import PlanTemplateRegistry
from agentic.planning.validator import ExecutionPlanValidator
from agentic.policy.agent_policy import DatabaseAgentPolicyProvider
from config.settings import Settings, get_settings
from core.enums import LLMProviderEnum
from core.runtime_config import current_runtime_config
from wiring.containers import ClientContainer, RegistryContainer


def _routing() -> PlannerRouting:
    """
    The planner's mode for this request, from the runtime settings
    (routing.provider, routing.local_fallback_to_remote, planner.timeout_s,
    turn.answer_reserve_s, llm.local.*). Local routing has no failover unless the fallback is on,
    and fits its prompt to the local model's budget.
    """

    config = current_runtime_config()
    local_only = config.local_routing and not config.routing_local_fallback_to_remote
    return PlannerRouting(
        local_only=local_only,
        use_fallback=not local_only,
        timeout_seconds=config.planner_timeout_s,
        answer_reserve_seconds=config.turn_answer_reserve_s,
        budget_model=config.local_model if config.local_routing else None,
        base_url=config.local_base_url,
    )


def _failover_client(*, clients: ClientContainer, settings: Settings) -> LLMClient | None:
    """PLANNER_FAILOVER_PROVIDER's client, or None when failover is off (bootstrap)."""

    if not settings.llm.PLANNER_FAILOVER_PROVIDER:
        return None
    return clients.llm_resolver.get(LLMProviderEnum(settings.llm.PLANNER_FAILOVER_PROVIDER))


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
            # Local first: planning costs no Groq quota, which the agents
            # share (review R18, measured 2026-09-30). Groq is the failover
            # when the local model is down, slow past PLANNER_TIMEOUT_S, or
            # errors; PLANNER_FAILOVER_PROVIDER="" turns that off.
            # routing.provider=local (runtime settings) keeps planning on the
            # local model alone unless routing.local_fallback_to_remote;
            # read per request (_routing).
            llm_client=clients.llm_resolver.get(LLMProviderEnum.LOCAL),
            fallback_llm_client=_failover_client(clients=clients, settings=settings),
            routing=_routing,
            prompt_builder=PlanningPromptBuilder(
                max_steps=max_steps,
                history_max_messages=settings.llm.PLANNER_HISTORY_MAX_MESSAGES,
                history_assistant_chars=settings.llm.PLANNER_HISTORY_ASSISTANT_CHARS,
            ),
            capability_catalog=capability_catalog,
            timeout_seconds=settings.llm.PLANNER_TIMEOUT_S,
            circuit_failures=settings.llm.PLANNER_CIRCUIT_FAILURES,
            circuit_open_seconds=settings.llm.PLANNER_CIRCUIT_OPEN_S,
            unavailable_retry_after_seconds=settings.llm.PLANNER_UNAVAILABLE_RETRY_AFTER_S,
        ),
        validator=ExecutionPlanValidator(max_steps=max_steps),
    )
