"""
LangGraph execution nodes.

This module contains thin adapters between LangGraph execution state
and the agent execution service.

AgentExecution owns agent-level execution logic.

AgentExecutionNode only:
    1. reads graph state
    2. builds AgentRequestDTO
    3. starts AgentExecution
    4. seeds retrieved evidence via AgentContinuationService (A1)
    5. invokes the request-scoped execution handle
    6. invokes AgentContinuationService for internal tool continuation
    7. converts the final AgentExecutionResult into graph updates

No step streams its answer: /chat/stream sends the guardrail-reviewed
text that AIOrchestrator.stream() already holds, so there is no second
generation here to diverge from what was reviewed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentic.agents.runtime.continuation import AgentContinuationService
from agentic.agents.runtime.lifecycle.termination import (
    AgentExecutionStatus,
    TerminationReason,
)
from agentic.decisions.decision import AgentDecisionType
from agentic.evaluation.answer import AnswerEvaluationSummary
from agentic.execution.aggregation.mapper import AgentResponseMapper
from agentic.execution.graph.state import (
    AgentDecisionUpdate,
    ExecutionArtifactUpdate,
    ExecutionGraphState,
    ExecutionStepUpdate,
)
from core.dto.agent import AgentRequestDTO
from core.dto.planning import ExecutionStepDTO

if TYPE_CHECKING:
    from agentic.agents.runtime.execution import (
        AgentExecution,
        AgentExecutionHandle,
        AgentExecutionResult,
    )


_UNANSWERED_TERMINAL_STATUSES = frozenset(
    {
        AgentExecutionStatus.PARTIAL,
        AgentExecutionStatus.FAILED,
        AgentExecutionStatus.CANCELLED,
    }
)


class AgentExecutionNode:
    """
    Thin LangGraph adapter for one agent execution.

    This class intentionally contains no:

        - retry logic
        - budget logic
        - lifecycle logic
        - decision validation
        - tool execution
        - agent delegation
        - planning
        - agent reasoning

    Those responsibilities belong to AgentExecution,
    AgentContinuationService, or the appropriate execution boundary.
    """

    def __init__(
        self,
        *,
        agent_execution: AgentExecution,
        continuation_service: AgentContinuationService,
    ) -> None:
        self._agent_execution = agent_execution
        self._continuation_service = continuation_service

    async def __call__(
        self,
        state: ExecutionGraphState,
        *,
        step: ExecutionStepDTO,
    ) -> dict[str, Any]:
        """
        Execute one agent step.

        LangGraph-specific information stays in this adapter.
        """

        request = self._build_agent_request(
            state=state,
            step=step,
        )

        handle = await self._agent_execution.start(
            agent_id=step.agent,
            request=request,
            reasoning_context=tuple(
                state["reasoning_context"],
            ),
        )

        handle.saved_steps = state.get("saved_steps") or 1

        if self._continuation_service.drafts_directly(handle):
            # A drafted document: one plain-text call, gated as general
            # knowledge (JA-125), not the decision loop.
            continuation_result = await self._continuation_service.draft_document(
                handle=handle,
            )
        else:
            # Start from retrieved sources, not the model's own knowledge (A1).
            await self._continuation_service.seed_evidence(handle=handle)

            initial_result = await handle.reason()

            continuation_result = await self._continuation_service.execute(
                handle=handle,
                initial_result=initial_result,
            )

        handle.record_execution_metrics(
            termination_reason=continuation_result.result.termination_reason,
        )

        return self._to_graph_update(
            handle=handle,
            result=continuation_result.result,
            action=continuation_result.action,
            evaluation_summary=continuation_result.evaluation_summary,
            reported_calls=continuation_result.reported_calls,
            step=step,
        )

    @staticmethod
    def _build_agent_request(
        *,
        state: ExecutionGraphState,
        step: ExecutionStepDTO,
    ) -> AgentRequestDTO:
        """
        Convert graph state and execution-plan step into
        the agent-facing request.

        `step.id` deliberately does not enter AgentRequestDTO.

        The step ID belongs to workflow execution and remains
        owned by the graph layer.
        """

        return AgentRequestDTO(
            conversation=state["conversation"],
            instruction=step.instruction,
            arguments=step.arguments,
            metadata=step.metadata,
            context=state["context"],
        )

    @staticmethod
    def _to_graph_update(
        *,
        handle: AgentExecutionHandle,
        result: AgentExecutionResult,
        action: Any | None,
        evaluation_summary: AnswerEvaluationSummary | None,
        step: ExecutionStepDTO,
        reported_calls: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """
        Convert an AgentExecutionResult into LangGraph state updates.

        Graph-specific step identity is added here rather than leaking
        it into AgentExecution.
        """

        update: dict[str, Any] = {
            "execution_state_updates": [
                ExecutionStepUpdate(
                    step_id=step.id,
                    status=result.status,
                    retry_count=result.retry_count,
                    started_at=result.started_at,
                    completed_at=result.completed_at,
                    error=result.error,
                    termination_reason=result.termination_reason,
                ),
            ],
        }

        if result.decision is not None:
            update["agent_decision_updates"] = [
                AgentDecisionUpdate(
                    step_id=step.id,
                    decision=result.decision,
                ),
            ]

            if result.decision.decision_type in (
                AgentDecisionType.FINAL,
                AgentDecisionType.NEED_INPUT,
            ):
                # NEED_INPUT is terminal-for-now (the agent is waiting
                # on the user, same as FINAL, not mid-continuation like
                # TOOL_CALL/DELEGATE) -- AgentResponseMapper.map() only
                # reads state.partial_response/termination_reason and
                # accumulated reasoning_context, both already set by
                # execution.py's NEED_INPUT branch.
                mapper = AgentResponseMapper(agent_name=handle.agent_id)

                response = mapper.map(
                    state=handle.lifecycle.state,
                    execution_id=handle.request.context.execution_id,
                    context=handle.reasoning_context,
                    evaluation_summary=evaluation_summary,
                    completion=handle.completion,
                    cut_off_signals=handle.cut_off_signals,
                )

                update["memory_updates"] = [
                    ExecutionArtifactUpdate(
                        key=step.id,
                        value=response,
                    ),
                ]

        # A turn the clock ended never reaches FINAL. The continuation
        # stored TURN_TIMED_OUT_MESSAGE on the lifecycle; map it so the
        # orchestrator does not substitute the generic tool-failure text.
        # The same applies to a provider failure (FAILED_LLM carries a
        # specific sentence) and every other terminal reason that never
        # produced a FINAL: each has a message in TERMINATION_MESSAGES.
        # FAILED_TOOL is left to the orchestrator, which knows whether a
        # gated send was rejected, failed after approval, or a tool
        # errored, and answers each with its own sentence.
        terminal_state = handle.lifecycle.state
        if (
            "memory_updates" not in update
            and terminal_state.status in _UNANSWERED_TERMINAL_STATUSES
            and terminal_state.termination_reason is not TerminationReason.FAILED_TOOL
            and isinstance(terminal_state.partial_response, str)
            and terminal_state.partial_response
        ):
            mapper = AgentResponseMapper(agent_name=handle.agent_id)
            update["memory_updates"] = [
                ExecutionArtifactUpdate(
                    key=step.id,
                    value=mapper.map(
                        state=handle.lifecycle.state,
                        execution_id=handle.request.context.execution_id,
                        context=handle.reasoning_context,
                        evaluation_summary=evaluation_summary,
                        completion=handle.completion,
                        cut_off_signals=handle.cut_off_signals,
                    ),
                ),
            ]

        if reported_calls:
            update["reported_calls"] = list(reported_calls)

        if action is not None:
            update["action"] = action

        return update
