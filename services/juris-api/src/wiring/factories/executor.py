"""
Execution runtime factory.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING

from langgraph.checkpoint.base import BaseCheckpointSaver

from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.runtime.delegation import DelegatedAgentRunner
from agentic.agents.runtime.lifecycle.budget import AgentExecutionBudget
from agentic.agents.runtime.retry import RetryClassifier
from agentic.collaboration.bus import CollaborationBus
from agentic.evaluation.answer import AnswerEvaluator, AnswerQualityPolicy
from agentic.evaluation.evidence_coverage import EvidenceCoverageJudge
from agentic.evaluation.similarity import EmbeddingSimilarity
from agentic.execution.config import (
    ExecutionRetryPolicy,
    ExecutionTimeoutPolicy,
)
from agentic.execution.executor import Executor
from agentic.execution.graph.builder import ExecutionGraphBuilder
from agentic.execution.graph.factory import ExecutionGraphFactory
from agentic.execution.runs import RunTracker
from agentic.execution.state import ExecutionStateAssembler
from agentic.policy.guard import AgentPolicyGuard
from agentic.policy.tool_permission import ToolPermissionGuard
from agentic.tools.library.parser import ParserTool
from agentic.tools.messaging.describe import MessageDescriber
from agentic.tools.runtime.invocation import ToolExecutionService
from application.services.sent_calls import SentCallsReader
from config.llm_providers import ProviderSpec
from core.exceptions.client import ClientInvalidResponseError
from core.llm_models import LOCAL_PROVIDER
from core.runtime_config import RuntimeConfig, current_runtime_config
from wiring.containers import ClientContainer, RegistryContainer
from wiring.factories.access_policy import create_agent_policy_provider
from wiring.factories.evaluation import build_faithfulness_backend, build_llm_judge

if TYPE_CHECKING:
    from adapters.clients.llm.internal import InternalLLMClient
    from application.services.compliance_log import StandaloneComplianceLogWriter
    from config.settings import Settings


def _library_available() -> bool:
    return current_runtime_config().rag_enabled


def agent_budget_for(
    providers: Mapping[str, ProviderSpec],
) -> Callable[[], AgentExecutionBudget]:
    """
    An agent's budget this turn: the defaults, with the time limit of the
    provider the turn's answer role (llm.query) resolved to, after the
    user's own choice and any fallback to local (agent_budget_s: 120 s
    hosted, 300 s local, where one decision took 66-117 s on CPU).
    """

    def budget() -> AgentExecutionBudget:
        provider = current_runtime_config().llm_query.provider
        return AgentExecutionBudget(max_execution_time_seconds=providers[provider].agent_budget_s)

    return budget


def turn_deadline_for(
    providers: Mapping[str, ProviderSpec],
    internal: InternalLLMClient,
) -> Callable[[RuntimeConfig], Awaitable[float]]:
    """
    A chat turn's deadline: turn.deadline_s when set explicitly, else the
    longest turn_deadline_s of the providers the turn uses (300 s local,
    90 s hosted): the routing and answer roles' resolved providers, and
    local when the internal calls (judges, prompt classifier,
    summarization) run there because the hosted one has no usable key. A turn on
    hosted models whose judges run locally needs the local model's time.
    AIOrchestrator caps it with the graph's 300 s timeout.
    """

    async def deadline(config: RuntimeConfig) -> float:
        if config.turn_deadline_s is not None:
            return config.turn_deadline_s
        used = {config.llm_routing.provider, config.llm_query.provider}
        if (await internal.route()).provider == LOCAL_PROVIDER:
            used.add(LOCAL_PROVIDER)
        return max(providers[provider].turn_deadline_s for provider in used)

    return deadline


def build_retry_classifier() -> RetryClassifier:
    """
    What an agent's reasoning call is retried for (review R1).

    Only unusable model output (empty, or not the requested schema): the
    model's output varies from call to call. 429s, 5xx, timeouts and
    connection errors are already retried by the provider SDK and then
    failed over (FailoverLLMClient); retrying them again here would
    multiply calls against a provider that is already down. Each retry
    also has to fit the remaining deadline (AgentExecutionHandle.reason()).
    """

    return RetryClassifier(
        retryable_exceptions=(ClientInvalidResponseError,),
    )


def create_executor(
    *,
    registries: RegistryContainer,
    clients: ClientContainer,
    settings: Settings,
    collaboration_bus: CollaborationBus,
    checkpointer: BaseCheckpointSaver,
    compliance_log: StandaloneComplianceLogWriter,
    run_tracker: RunTracker,
    describe_message: MessageDescriber,
) -> Executor:
    """
    Create the configured execution runtime.
    """
    policy_provider = create_agent_policy_provider()

    policy_guard = AgentPolicyGuard(
        tool_permission_guard=ToolPermissionGuard(),
    )

    retry_policy = ExecutionRetryPolicy()
    retry_classifier = build_retry_classifier()
    timeout_policy = ExecutionTimeoutPolicy()

    graph_builder = ExecutionGraphBuilder()

    tool_execution_service = ToolExecutionService(
        tool_registry=registries.tool_registry,
    )

    # Reuses the process-lifetime embedding provider already loaded for
    # RAG retrieval (clients.embedding_provider) rather than loading a
    # second copy of the model. Groundedness goes through the same
    # legacy/ragas FaithfulnessBackend switch RAG evaluation uses
    # (settings.llm.faithfulness_backend, default "legacy") -- this
    # factory doesn't choose or hardcode either implementation.
    answer_evaluator = AnswerEvaluator(
        similarity=EmbeddingSimilarity(
            embedding_provider=clients.embedding_provider,
        ),
        faithfulness_backend=build_faithfulness_backend(
            settings=settings,
            cache=clients.cache,
            llm_resolver=clients.llm_resolver,
        ),
    )
    # Both agents (legal, contract) answer legal questions, which must be
    # grounded in retrieved sources (A1). enforce_citations stays False
    # until the citation thresholds can be calibrated (K14).
    answer_quality_policy = AnswerQualityPolicy(
        require_evidence=True,
        allow_general_knowledge=settings.llm.ALLOW_GENERAL_KNOWLEDGE,
    )

    graph_factory = ExecutionGraphFactory(
        builder=graph_builder,
        agent_registry=registries.agent_registry,
        tool_registry=registries.tool_registry,
        agent_policy_provider=policy_provider,
        agent_policy_guard=policy_guard,
        retry_policy=retry_policy,
        retry_classifier=retry_classifier,
        tool_execution_service=tool_execution_service,
        collaboration_bus=collaboration_bus,
        answer_evaluator=answer_evaluator,
        answer_quality_policy=answer_quality_policy,
        checkpointer=checkpointer,
        compliance_log=compliance_log,
        no_evidence_tool_steps=settings.llm.NO_EVIDENCE_TOOL_STEPS,
        agent_budget=agent_budget_for(settings.llm.LLM_PROVIDERS),
        # One judge-model call after the seed retrieval: retrieval
        # scores can't tell an off-corpus question from a covered one
        # on this corpus (see agentic/evaluation/evidence_coverage.py).
        # Same cached, temperature-0 judge as the answer gate.
        evidence_coverage_judge=EvidenceCoverageJudge(
            judge=build_llm_judge(
                settings=settings,
                cache=clients.cache,
                llm_resolver=clients.llm_resolver,
            ),
        ),
        # rag.enabled, read per turn (core.runtime_config): off means no
        # library, no seed retrieval, no evidence scoring.
        library_available=_library_available,
        # So an agent doesn't ask to send again what this turn already sent.
        sent_calls=SentCallsReader(session_factory=session_factory),
        describe_message=describe_message,
    )

    # A delegated agent's turn runs on the same runtime as a plan step:
    # every agent's bus handler is a DelegatedAgentRunner, never the agent
    # itself (agents don't execute tools). Delegation stays disabled by
    # policy (AgentPolicyGuard.check_delegation()).
    for agent_id in registries.agent_registry.keys():
        collaboration_bus.register(
            agent=agent_id,
            handler=DelegatedAgentRunner(
                agent_id=agent_id,
                agent_execution=graph_factory.agent_execution(),
                continuation_service=graph_factory.continuation_service(),
            ),
        )

    state_assembler = ExecutionStateAssembler()

    attachment_parser = registries.tool_registry.resolve(key="parser")

    if not isinstance(attachment_parser, ParserTool):
        raise TypeError("The 'parser' tool must be a ParserTool to parse chat attachments.")

    return Executor(
        graph_factory=graph_factory,
        state_assembler=state_assembler,
        timeout_policy=timeout_policy,
        tool_execution_service=tool_execution_service,
        attachment_parser=attachment_parser,
        run_tracker=run_tracker,
    )
