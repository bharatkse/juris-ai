"""
Runtime agent composition.

Creates and registers all AI agents.

Responsibilities:

* Create agent instances
* Choose the agents' LLM client (the llm.query role, with optional local failover)
* Register agents

Agents' CollaborationBus handlers are DelegatedAgentRunners, registered by
the executor factory (a delegated turn runs on the execution runtime, not
on the agent). No business logic belongs in this module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.failover import FailoverLLMClient
from adapters.observability.logger import get_logger
from agentic.agents.contract import ContractAgent
from agentic.agents.legal import LegalAgent
from agentic.agents.prompts.token_budget import (
    DEFAULT_RESERVED_OUTPUT_TOKENS,
    FIXED_SAFETY_MARGIN_TOKENS,
    context_window_for,
    estimate_tokens,
    install_model_budgets,
)
from config.model_budget import merge_budget_overrides, models_without_budget
from core.dto.clients.llm import LLMRequestDTO
from core.dto.inference import InferencePolicy
from core.llm_models import LOCAL_PROVIDER
from core.llm_roles import LLMRoleEnum
from wiring.containers import ClientContainer, RegistryContainer
from wiring.factories.llm_resolver import RoleBoundLLMClient, RoleLLMResolver

if TYPE_CHECKING:
    from config.llm import LLMSettings
    from config.settings import Settings

log = get_logger(__name__)


def install_token_budgets(llm: LLMSettings) -> None:
    """
    Install LLM_MODEL_BUDGETS over the code defaults, and warn about any
    LLM_MODEL_CATALOG model left without a budget: a role may still name
    it, and its prompts are then fitted to the small unknown-model
    fallback (budget_for()).
    """

    budgets = merge_budget_overrides(llm.LLM_MODEL_BUDGETS)
    install_model_budgets(budgets)
    unbudgeted = models_without_budget(llm.LLM_MODEL_CATALOG, budgets)
    if unbudgeted:
        log.warning(
            "LLM_MODEL_CATALOG models with no token budget; add them to LLM_MODEL_BUDGETS.",
            extra={"operation": "startup", "models": unbudgeted},
        )


def register_agents(
    *,
    settings: Settings,
    clients: ClientContainer,
    registries: RegistryContainer,
) -> None:
    """
    Create and register all runtime agents in the AgentRegistry.

    Agent instances themselves remain stateless.

    Per-model token budgets (window, request cap, output reserve) are
    installed here from LLM_MODEL_BUDGETS over the config defaults, so
    every prompt the agents build is fitted to the account's real
    per-request cap (8000 tokens on some accounts), not the model's
    131072-token window.
    """
    install_token_budgets(settings.llm)

    inference_policy = InferencePolicy(
        default_temperature=settings.llm.LLM_TEMPERATURE,
        default_top_p=settings.llm.LLM_TOP_P,
        default_max_output_tokens=settings.llm.LLM_MAX_OUTPUT_TOKENS,
    )

    llm_client = build_agent_llm_client(
        settings=settings,
        clients=clients,
    )

    legal_agent = LegalAgent(
        llm_client=llm_client,
        inference_policy=inference_policy,
    )

    contract_agent = ContractAgent(
        llm_client=llm_client,
        inference_policy=inference_policy,
    )

    registries.agent_registry.register(
        component=legal_agent,
    )

    registries.agent_registry.register(
        component=contract_agent,
    )


def build_agent_llm_client(
    *,
    settings: Settings,
    clients: ClientContainer,
) -> LLMClient:
    """
    The LLM client every agent reasons with.

    The llm.query role's model (core/llm_roles.py),
    resolved per call from the turn's runtime config. With LLM_LOCAL set to
    a local backend, wrapped in a FailoverLLMClient that repeats a call on
    the local Ollama client when the query provider is unavailable (review
    R2); never when the query role is itself local.

    A failed-over call reuses the prompt as built: the messages are plain
    role/content, which Ollama renders with the local model's own chat
    template. Agents never send tools= (review A19: on Ollama that output
    is unconstrained and out-of-list calls vanish); the decision schema
    limits tool names instead. What differs is the context window, so a
    prompt budgeted for a hosted model that doesn't fit the local model's window is
    not failed over, and speed: a call is failed over only with
    LLM_LOCAL_FAILOVER_MIN_SECONDS of its deadline left, and cut off at
    the deadline.
    """

    primary = RoleBoundLLMClient(
        resolver=RoleLLMResolver(
            resolver=clients.llm_resolver, catalog=settings.llm.LLM_MODEL_CATALOG
        ),
        role=LLMRoleEnum.QUERY,
    )

    if not settings.llm.agent_local_failover:
        return primary

    fallback = clients.llm_resolver.get(LOCAL_PROVIDER)
    fallback_window = context_window_for(fallback.model)

    def fits_fallback(request: LLMRequestDTO) -> bool:
        prompt_tokens = sum(estimate_tokens(message.content) for message in request.messages)
        output_tokens = request.inference.max_output_tokens or DEFAULT_RESERVED_OUTPUT_TOKENS

        return prompt_tokens + output_tokens + FIXED_SAFETY_MARGIN_TOKENS <= fallback_window

    return FailoverLLMClient(
        primary=primary,
        fallback=fallback,
        fits_fallback=fits_fallback,
        min_fallback_seconds=settings.llm.LLM_LOCAL_FAILOVER_MIN_SECONDS,
    )
