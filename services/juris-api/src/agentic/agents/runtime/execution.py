"""
Agent execution service.

This module contains the runtime logic for executing one agent request.

AgentExecution is intentionally independent of LangGraph; replay.py keeps
its decisions across a pause.

Responsibilities:
    - resolve the agent
    - resolve the agent policy
    - create request-scoped execution state
    - enforce lifecycle budgets
    - execute bounded reasoning
    - validate agent decisions
    - enforce agent policy
    - translate decisions into actions/results
    - apply retry policy
    - return AgentExecutionResult

This class does not:
    - build or modify LangGraph graphs
    - execute tools
    - invoke another agent directly
    - perform planning
    - mutate global execution state

AgentExecutionHandle owns one request-scoped continuation lifecycle.
It is never stored by AgentExecution and must not be shared between
concurrent executions.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, cast

from adapters.observability.error_text import error_text
from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from agentic.agents.base import AnswerStyle, BaseAgent, UnfinishedAnswer
from agentic.agents.runtime.decision_metrics import RejectionCause, record_rejection
from agentic.agents.runtime.feedback import runtime_feedback
from agentic.agents.runtime.lifecycle.budget import AgentExecutionBudget
from agentic.agents.runtime.lifecycle.guard import BudgetGuard
from agentic.agents.runtime.lifecycle.lifecycle import AgentLifecycle
from agentic.agents.runtime.lifecycle.state import AgentExecutionStatus, AgentState
from agentic.agents.runtime.lifecycle.termination import (
    FAILED_LLM_MESSAGE,
    OUTPUT_TRUNCATED_MESSAGE,
    PROVIDER_LIMIT_MESSAGE,
    PROVIDER_RATE_LIMITED_MESSAGE,
    PROVIDER_TIMEOUT_MESSAGE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    TURN_TIMED_OUT_MESSAGE,
    AgentTerminator,
    TerminationReason,
)
from agentic.agents.runtime.replay import SAVED_STEPS, saved_since_2, saved_step, step_name
from agentic.agents.runtime.retry import RetryClassifier
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.decisions.validator import (
    AgentDecisionValidationError,
    AgentDecisionValidator,
)
from agentic.execution.config import ExecutionRetryPolicy
from agentic.policy.agent_policy import AgentPolicyProvider
from agentic.policy.guard import AgentPolicyGuard
from agentic.policy.schemas import AgentPolicy
from agentic.registry.protocols import AgentRegistryProtocol, ToolRegistryProtocol
from agentic.tools.constants import GATED_TOOLS
from core.completion import Completion, completion_scope
from core.deadline import deadline_within, remaining_seconds
from core.dto.agent import AgentRequestDTO
from core.dto.agent_action import AgentActionRequestDTO
from core.dto.tool import RetrievedContentDTO
from core.enums import (
    ActionTypeEnum,
    ExecutionStatusEnum,
)
from core.exceptions.client import (
    ClientError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientTimeoutError,
)

logger = get_logger(__name__)

# The saved step a decision is kept in (replay.py).
DECIDE_STEP = "agent_decision"
REWRITE_STEP = "rewrite_answer"

# Kept back from a rewrite for the answer checks that follow it.
_ANSWER_CHECKS_SECONDS = 10.0


def llm_failure_message(exc: BaseException) -> str:
    """
    The user-facing sentence for a reasoning call that failed.

    A provider limit, a provider outage and a provider timeout need
    different advice, so FAILED_LLM is not one generic string.
    """

    if isinstance(exc, ClientRequestTooLargeError):
        return PROVIDER_LIMIT_MESSAGE
    if isinstance(exc, ClientRateLimitError):
        return PROVIDER_RATE_LIMITED_MESSAGE
    if isinstance(exc, ClientTimeoutError | TimeoutError):
        return PROVIDER_TIMEOUT_MESSAGE
    if isinstance(exc, ClientOutputTruncatedError):
        # Before ClientError: it is a ClientProviderError, but the provider
        # answered; the answer was too long for the output cap.
        return OUTPUT_TRUNCATED_MESSAGE
    if isinstance(exc, ClientInvalidResponseError):
        return FAILED_LLM_MESSAGE
    if isinstance(exc, ClientError):
        return PROVIDER_UNAVAILABLE_MESSAGE
    return FAILED_LLM_MESSAGE


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


@dataclass(slots=True, frozen=True)
class AgentExecutionResult:
    """
    Result produced by one bounded agent execution slice.

    This object is independent of LangGraph.

    The LangGraph adapter is responsible for converting this result
    into graph-state updates.

    A COMPLETED result with an action means that the agent has completed
    a reasoning decision and produced an action request. It does not mean
    that the requested action has been executed.
    """

    status: ExecutionStatusEnum
    retry_count: int
    started_at: datetime
    completed_at: datetime
    termination_reason: str | None = None
    error: str | None = None
    partial_response: str | None = None
    decision: AgentDecision | None = None
    action: AgentActionRequestDTO | None = None


class _AgentReasoningFailure(Exception):
    """Internal marker that identifies failures from the LLM reasoning call."""

    def __init__(self, cause: Exception) -> None:
        super().__init__(str(cause))
        self.cause = cause


class AgentExecutionHandle:
    """
    Request-scoped continuation handle for one agent execution.

    This object owns all mutable state associated with one agent
    execution lifecycle.

    It must:
        - belong to exactly one execution
        - never be stored globally
        - never be shared between concurrent requests

    AgentExecution creates the handle and remains stateless.

    The handle does not:
        - execute tools
        - invoke another agent directly
        - build LangGraph graphs
        - perform planning
    """

    def __init__(
        self,
        *,
        agent: BaseAgent,
        agent_id: str,
        request: AgentRequestDTO,
        policy: AgentPolicy,
        lifecycle: AgentLifecycle,
        retry_classifier: RetryClassifier,
        retry_policy: ExecutionRetryPolicy,
        max_attempts: int,
        decision_validator: AgentDecisionValidator,
        agent_policy_guard: AgentPolicyGuard,
        reasoning_context: tuple[
            RetrievedContentDTO,
            ...,
        ] = (),
    ) -> None:
        self._agent = agent
        self._agent_id = agent_id
        self._request = request
        self._policy = policy
        self._lifecycle = lifecycle
        self._retry_classifier = retry_classifier
        self._retry_policy = retry_policy
        self._max_attempts = max_attempts
        self._decision_validator = decision_validator
        self._agent_policy_guard = agent_policy_guard

        self._attempt_count = 0
        # Every reasoning LLM call, retries and re-asks included (M1).
        self._reasoning_calls = 0
        # Whether the seed retrieval found evidence that addresses the
        # question: "unknown" until AgentContinuationService.seed_evidence
        # decides, then "covered" or "miss" (no evidence, or the coverage
        # judge said the passages don't address it).
        self.evidence_coverage: str = "unknown"
        # Whether the turn has a library to search, once seed_evidence looked:
        # a resume keeps to it if an admin has switched it since.
        self.library_available: bool | None = None
        # Which steps the turn saves (replay.py); set from the graph's state.
        self.saved_steps = SAVED_STEPS
        # The call that wrote the current answer.
        self.completion = Completion()
        # Why the answer looked cut off (evaluation/cut_off.py): when it was
        # first proposed, and again after its rewrite.
        self.cut_off_signals: list[str] = []
        # One rewrite of a cut-off answer per execution, whatever became of it.
        self.answer_rewritten = False
        self._last_decision: AgentDecision | None = None
        self._closed = False
        self._reasoning_context = reasoning_context

    @property
    def state(self) -> AgentState:
        """Return the request-scoped agent state."""

        return self._lifecycle.state

    @property
    def lifecycle(self) -> AgentLifecycle:
        """Return the request-scoped lifecycle controller."""

        return self._lifecycle

    @property
    def request(self) -> AgentRequestDTO:
        """Return the original agent request."""

        return self._request

    @property
    def policy(self) -> AgentPolicy:
        """Return the resolved policy for this agent execution."""

        return self._policy

    @property
    def agent_id(self) -> str:
        """Return the agent identifier."""

        return self._agent_id

    @property
    def last_decision(self) -> AgentDecision | None:
        """Return the most recently produced decision."""

        return self._last_decision

    @property
    def reasoning_context(
        self,
    ) -> tuple[
        RetrievedContentDTO,
        ...,
    ]:
        """Return the evidence supplied to the current reasoning slice."""

        return self._reasoning_context

    def extend_reasoning_context(
        self,
        *,
        context: tuple[
            RetrievedContentDTO,
            ...,
        ],
    ) -> None:
        """
        Extend the reasoning context for a future continuation slice.

        The context belongs exclusively to this request-scoped handle.

        A new tuple is created rather than mutating an externally supplied
        collection, preserving isolation between concurrent executions.
        """

        if self._closed:
            raise RuntimeError(
                "Agent execution handle is already closed.",
            )

        if self._lifecycle.state.status is not AgentExecutionStatus.RUNNING:
            raise RuntimeError(
                "Agent execution handle is not running.",
            )

        if not context:
            return

        self._reasoning_context = (
            *self._reasoning_context,
            *context,
        )

    def partial_result(self) -> AgentExecutionResult:
        """
        Return the current request-scoped state as a PARTIAL result.

        Continuation services use this when a downstream action consumes
        the remaining lifecycle budget.
        """

        return self._build_partial_result(
            decision=self._last_decision,
        )

    def terminal_result(self) -> AgentExecutionResult:
        """
        Return the current terminal state as an execution result.

        Continuation services use this after explicitly transitioning
        the request-scoped lifecycle to a terminal state.
        """

        return self._build_terminal_result()

    async def reason(self) -> AgentExecutionResult:
        """
        Execute one bounded reasoning cycle using the same lifecycle.

        This method may be called again in a future continuation slice,
        provided the execution has not reached a terminal state.

        It does not execute TOOL_CALL or DELEGATE actions.
        """

        if self._closed:
            raise RuntimeError(
                "Agent execution handle is already closed.",
            )

        if self._lifecycle.state.status is not AgentExecutionStatus.RUNNING:
            return self._build_terminal_result()

        self._attempt_count += 1

        try:
            return await self._execute_reasoning_attempt()

        except asyncio.CancelledError:
            self._lifecycle.cancel()
            raise

        except _AgentReasoningFailure as failure:
            exc = failure.cause

            # The provider call was cut off because the turn clock ran
            # out (LLMClient waits only for remaining_seconds()). That
            # is a partial timeout, not an LLM failure: failing it
            # drops the turn into the generic execution-failed string.
            if isinstance(exc, TimeoutError | ClientTimeoutError) and (
                not self._lifecycle.check_time().allowed
            ):
                self._lifecycle.partial(TerminationReason.PARTIAL_TIMEOUT)
                if not self.state.partial_response:
                    self._lifecycle.set_partial_response(TURN_TIMED_OUT_MESSAGE)
                self._closed = True
                return self._build_partial_result()

            retryable = self._retry_classifier.is_retryable(
                error=exc,
            )

            # The retry being scheduled is number attempt_count: after the
            # first attempt fails, this is retry 1.
            retry_count = self._attempt_count
            retry_delay = (
                self._retry_policy.delay_seconds(retry_count=retry_count)
                if retryable and self._attempt_count < self._max_attempts
                else 0.0
            )
            time_left = self._retry_time_left()

            if (
                retryable
                and self._attempt_count < self._max_attempts
                and time_left < retry_delay + self._retry_policy.min_attempt_seconds
            ):
                # Not enough time for the backoff and a whole attempt: the
                # deadline doesn't cancel an LLM call, so a late retry
                # would overrun the turn and the graph timeout.
                logger.warning(
                    "Agent reasoning attempt failed; not retrying, too little time left.",
                    extra={
                        "operation": "agent_execution_retry_skipped_deadline",
                        "execution_id": self._request.context.execution_id,
                        "thread_id": self._request.context.thread_id,
                        "agent_id": self._agent_id,
                        "attempt": self._attempt_count,
                        "time_left_seconds": round(time_left, 1),
                        "retry_delay_seconds": retry_delay,
                        "min_attempt_seconds": self._retry_policy.min_attempt_seconds,
                        "error_type": type(exc).__name__,
                    },
                )
                retryable = False

            if retryable and self._attempt_count < self._max_attempts:
                logger.warning(
                    "Agent reasoning attempt failed; retrying.",
                    extra={
                        "operation": "agent_execution_retry",
                        "execution_id": self._request.context.execution_id,
                        "thread_id": self._request.context.thread_id,
                        "agent_id": self._agent_id,
                        "attempt": self._attempt_count,
                        "retry_count": retry_count,
                        "max_attempts": self._max_attempts,
                        "retry_delay_seconds": retry_delay,
                        "error_type": type(exc).__name__,
                    },
                )

                await asyncio.sleep(retry_delay)

                return await self.reason()

            logger.error(
                "Agent reasoning failed.",
                extra={
                    "operation": "agent_reasoning",
                    "execution_id": self._request.context.execution_id,
                    "thread_id": self._request.context.thread_id,
                    "agent_id": self._agent_id,
                    "attempt": self._attempt_count,
                    "retry_count": max(self._attempt_count - 1, 0),
                    "max_attempts": self._max_attempts,
                    "retryable": retryable,
                    "error_type": type(exc).__name__,
                },
                exc_info=True,
            )

            if not self.state.partial_response:
                self._lifecycle.set_partial_response(llm_failure_message(exc))

            self._lifecycle.fail(
                TerminationReason.FAILED_LLM,
            )

            self._closed = True

            return AgentExecutionResult(
                status=ExecutionStatusEnum.FAILED,
                termination_reason=TerminationReason.FAILED_LLM.value,
                error=error_text(exc),
                partial_response=self.state.partial_response,
                decision=self._last_decision,
                action=None,
                retry_count=max(self._attempt_count - 1, 0),
                started_at=self._started_at,
                completed_at=datetime.now(UTC),
            )

        except Exception as exc:
            # Validation, policy, lifecycle, and action-construction failures
            # are not LLM failures and must never enter the retry classifier.
            logger.error(
                "Agent execution failed outside the LLM reasoning boundary.",
                extra={
                    "operation": "agent_execution",
                    "execution_id": self._request.context.execution_id,
                    "thread_id": self._request.context.thread_id,
                    "agent_id": self._agent_id,
                    "attempt": self._attempt_count,
                    "retry_count": max(self._attempt_count - 1, 0),
                    "max_attempts": self._max_attempts,
                    "retryable": False,
                    "error_type": type(exc).__name__,
                },
                exc_info=True,
            )

            self._lifecycle.fail(
                TerminationReason.FAILED_LLM,
            )

            self._closed = True

            return AgentExecutionResult(
                status=ExecutionStatusEnum.FAILED,
                termination_reason=TerminationReason.FAILED_LLM.value,
                error=error_text(exc),
                partial_response=self.state.partial_response,
                decision=self._last_decision,
                action=None,
                retry_count=max(self._attempt_count - 1, 0),
                started_at=self._started_at,
                completed_at=datetime.now(UTC),
            )

    async def write_answer(
        self,
        *,
        question: str,
        style: AnswerStyle,
        reference: tuple[RetrievedContentDTO, ...] = (),
        correction: str | None = None,
    ) -> str | None:
        """
        One answer as plain text, under the same budgets as reason().

        Uses a step and an iteration and runs within the turn's time
        left. Returns None when the lifecycle refused it or the call
        failed; the lifecycle then holds the terminal reason and its
        user-facing sentence (a timeout is PARTIAL_TIMEOUT, any other
        failure FAILED_LLM with the provider-specific message).
        """

        if self._closed or self._lifecycle.state.status is not AgentExecutionStatus.RUNNING:
            return None

        for check in (self._lifecycle.begin_step, self._lifecycle.begin_iteration):
            if not check().allowed:
                self._closed = True
                return None

        turn_elapsed = (datetime.now(UTC) - self.state.started_at).total_seconds()
        turn_remaining = self.state.budget.max_execution_time_seconds - turn_elapsed

        self._reasoning_calls += 1
        try:
            with deadline_within(max(turn_remaining, 0.0)), completion_scope() as completion:
                text = await self._agent.write_answer(
                    question=question,
                    style=style,
                    reference=reference,
                    correction=correction,
                )
            self.completion = completion
            return text
        except asyncio.CancelledError:
            self._lifecycle.cancel()
            raise
        except Exception as exc:
            logger.error(
                "Writing the answer failed.",
                extra={
                    "operation": "agent_write_answer",
                    "execution_id": self._request.context.execution_id,
                    "agent_id": self._agent_id,
                    "error_type": type(exc).__name__,
                },
            )
            if isinstance(exc, TimeoutError | ClientTimeoutError) and (
                not self._lifecycle.check_time().allowed
            ):
                self._lifecycle.partial(TerminationReason.PARTIAL_TIMEOUT)
            else:
                if not self.state.partial_response:
                    self._lifecycle.set_partial_response(llm_failure_message(exc))
                self._lifecycle.fail(TerminationReason.FAILED_LLM)
            self._closed = True
            return None

    async def rewrite_answer(
        self,
        *,
        question: str,
        style: AnswerStyle,
        reference: tuple[RetrievedContentDTO, ...],
        unfinished: UnfinishedAnswer,
    ) -> str | None:
        """
        Write a cut-off answer again, whole, as plain text: once per
        execution, and only if a whole call and the checks after it still fit
        the turn. None when it wasn't written. Never ends the execution: the
        caller still has the answer that was cut off.
        """

        if (
            self.answer_rewritten
            or self._closed
            or self._lifecycle.state.status is not AgentExecutionStatus.RUNNING
        ):
            return None

        def count() -> None:
            self.answer_rewritten = True
            self._lifecycle.begin_step()
            self._lifecycle.begin_iteration()

        async def write() -> dict[str, Any] | None:
            time_left = self._retry_time_left() - _ANSWER_CHECKS_SECONDS
            if (
                not self._lifecycle.has_room_for_a_call()
                or time_left < self._retry_policy.min_attempt_seconds
            ):
                return None
            # Before the call: the clock must not run out on its counting.
            count()
            self._reasoning_calls += 1
            text: str | None = None
            try:
                with deadline_within(time_left), completion_scope() as completion:
                    text = await self._agent.write_answer(
                        question=question,
                        style=style,
                        reference=reference,
                        unfinished=unfinished,
                    )
            except asyncio.CancelledError:
                self._lifecycle.cancel()
                raise
            except Exception as exc:
                logger.warning(
                    "Rewriting a cut-off answer failed; keeping the answer.",
                    extra={
                        "operation": "agent_rewrite_answer",
                        "execution_id": self._request.context.execution_id,
                        "agent_id": self._agent_id,
                        "error_type": type(exc).__name__,
                    },
                )
            return {
                "text": text or None,
                "provider": completion.provider,
                "model": completion.model,
                "finish_reason": completion.finish_reason,
            }

        written = await saved_since_2(REWRITE_STEP, self.saved_steps, write)
        if written is None:
            return None
        if not self.answer_rewritten:
            # Written before the pause; this run has yet to count it.
            count()
        if written["text"]:
            self.completion = Completion(
                provider=written["provider"],
                model=written["model"],
                finish_reason=written["finish_reason"],
            )
        return cast("str | None", written["text"])

    def accept_final(self, *, answer: str, reason: str) -> AgentExecutionResult:
        """
        Record a FINAL the runtime has already gated, and complete.

        For answers produced outside reason() (the general-knowledge
        path): the decision is recorded like a model FINAL so the graph
        node maps it, and the lifecycle ends COMPLETED.
        """

        decision = AgentDecision(
            decision_type=AgentDecisionType.FINAL,
            final_response=answer,
            reason=reason,
        )
        self._last_decision = decision
        result = self._handle_decision(decision=decision)
        self._lifecycle.complete()
        self._closed = True
        return result

    def _retry_time_left(self) -> float:
        """
        Seconds a retry could still use: the lesser of what remains of
        this turn's time budget and of the enclosing deadline (the graph
        timeout, core.deadline).
        """

        turn_elapsed = (datetime.now(UTC) - self.state.started_at).total_seconds()
        turn_left = self.state.budget.max_execution_time_seconds - turn_elapsed
        deadline_left = remaining_seconds()

        return turn_left if deadline_left is None else min(turn_left, deadline_left)

    async def _execute_reasoning_attempt(
        self,
    ) -> AgentExecutionResult:
        """Execute one reasoning/validation/decision cycle."""

        started_at = self._started_at

        # --------------------------------------------------------------
        # 1. Total execution-step budget
        # --------------------------------------------------------------

        step_budget = self._lifecycle.begin_step()

        if not step_budget.allowed:
            self._closed = True

            return self._build_partial_result()

        # --------------------------------------------------------------
        # 2. Agent iteration budget
        # --------------------------------------------------------------

        iteration_budget = self._lifecycle.begin_iteration()

        if not iteration_budget.allowed:
            self._closed = True

            return self._build_partial_result()

        # --------------------------------------------------------------
        # 3. Agent reasoning
        # --------------------------------------------------------------

        # The turn's time budget is checked between steps; a reasoning
        # call that outlives it is wasted (the next step is refused). Its
        # deadline lets a slow fallback LLM call be skipped or cut short
        # (core.deadline, FailoverLLMClient).
        turn_elapsed = (datetime.now(UTC) - self.state.started_at).total_seconds()
        turn_remaining = self.state.budget.max_execution_time_seconds - turn_elapsed

        try:
            decision, replayed = await self._decide(time_left=max(turn_remaining, 0.0))
        except Exception as exc:
            if isinstance(exc, ClientInvalidResponseError):
                self._record_rejection(cause="parse_failure")
            elif isinstance(exc, ClientOutputTruncatedError):
                self._record_rejection(cause="output_truncated")
            # Only failures originating from the actual agent/LLM reasoning
            # call are eligible for RetryClassifier evaluation.
            raise _AgentReasoningFailure(exc) from exc

        if not replayed:
            metrics.record_agent_decision(
                agent=self._agent_id,
                decision_type=decision.decision_type.value,
            )
        self._last_decision = decision

        # --------------------------------------------------------------
        # 4. Validate structured decision
        # --------------------------------------------------------------

        try:
            decision = self._decision_validator.validate(
                decision,
            )

        except AgentDecisionValidationError as exc:
            self._record_rejection(cause="invalid_decision")
            # The validator's messages name only decision types and
            # payload fields, so they are safe to show the model.
            if self._may_correct(
                feedback=f"Your previous decision was rejected: {exc} Return one valid decision.",
            ):
                return await self._execute_reasoning_attempt()

            self._lifecycle.fail(
                TerminationReason.FAILED_VALIDATION,
            )

            self._closed = True

            return AgentExecutionResult(
                status=ExecutionStatusEnum.FAILED,
                termination_reason=TerminationReason.FAILED_VALIDATION.value,
                error=error_text(exc),
                partial_response=self.state.partial_response,
                decision=decision,
                action=None,
                retry_count=max(self._attempt_count - 1, 0),
                started_at=started_at,
                completed_at=datetime.now(UTC),
            )

        self._last_decision = decision

        # --------------------------------------------------------------
        # 6. Decision retention budget
        # --------------------------------------------------------------

        decision_budget = self._lifecycle.begin_decision()

        if not decision_budget.allowed:
            self._closed = True

            return self._build_partial_result(
                decision=decision,
            )

        # --------------------------------------------------------------
        # 7. A tool the agent may not use: say which tools it may use
        #    and ask again, within the correction budget.
        # --------------------------------------------------------------

        if (
            decision.decision_type is AgentDecisionType.TOOL_CALL
            and decision.tool_call is not None
            and not self._agent_policy_guard.check_tool(
                policy=self._policy,
                tool_name=decision.tool_call.tool_name,
            ).allowed
        ):
            tool_name = decision.tool_call.tool_name
            listed = any(spec.name == tool_name for spec in self._request.tool_catalog)
            self._record_rejection(
                cause="policy_denied_listed" if listed else "policy_denied_unlisted",
                tool_name=tool_name,
            )
            if self._may_correct(
                feedback=self._tool_not_available_feedback(tool_name),
            ):
                return await self._execute_reasoning_attempt()

        # --------------------------------------------------------------
        # 8. Decision handling
        # --------------------------------------------------------------

        result = self._handle_decision(
            decision=decision,
        )

        # Agent lifecycle state, not the externally mapped
        # ExecutionStatusEnum, determines whether this handle is closed.
        #
        # TOOL_CALL and DELEGATE intentionally leave the lifecycle RUNNING
        # because their requested work has not yet been executed and the
        # agent may need to reason again after the executor supplies the
        # resulting information.
        if self.state.status in {
            AgentExecutionStatus.COMPLETED,
            AgentExecutionStatus.FAILED,
            AgentExecutionStatus.PARTIAL,
            AgentExecutionStatus.CANCELLED,
        }:
            self._closed = True

        return result

    async def _decide(self, *, time_left: float) -> tuple[AgentDecision, bool]:
        """
        The agent's next decision, and whether it was made before the turn
        paused. A resumed turn takes its saved decisions and asks the model
        only for new ones, so it can't word a sent message differently.

        A saved decision is only what the agent wants. Whatever uses it checks
        permissions, budgets and approvals again.
        """

        errors: list[Exception] = []
        made: list[AgentDecision] = []

        async def ask() -> dict[str, Any]:
            self._reasoning_calls += 1
            try:
                with deadline_within(time_left), completion_scope() as completion:
                    decision = await self._agent._reason(
                        request=self._request,
                        context=self._reasoning_context,
                    )
            except Exception as exc:
                # Saved as well, without its text: a failed step would be
                # done again on a replay, and move the decisions after it.
                errors.append(exc)
                return {"failed": True}
            made.append(decision)
            return {
                "decision": decision.model_dump(mode="json"),
                "provider": completion.provider,
                "model": completion.model,
                "finish_reason": completion.finish_reason,
            }

        while True:
            saved = await saved_step(step_name(DECIDE_STEP, self.saved_steps), ask)

            if errors:
                raise errors[0]
            if "failed" in saved:
                # Failed before the pause and was tried again then.
                continue

            self.completion = Completion(
                provider=saved["provider"],
                model=saved["model"],
                finish_reason=saved["finish_reason"],
            )
            return AgentDecision.model_validate(saved["decision"]), not made

    def _record_rejection(self, *, cause: RejectionCause, tool_name: str | None = None) -> None:
        record_rejection(
            agent_id=self._agent_id,
            execution_id=self._request.context.execution_id,
            attempt=self._attempt_count,
            cause=cause,
            tool_name=tool_name,
            plan_arguments=self._request.arguments,
        )

    @property
    def attempt_count(self) -> int:
        """Reasoning attempts so far (retries included)."""

        return self._attempt_count

    def record_execution_metrics(self, *, termination_reason: str | None) -> None:
        """
        Count this finished execution with the tool and reasoning LLM calls
        it made (M1). Called once by the graph node that ran it.
        """

        metrics.record_agent_execution(
            agent=self._agent_id,
            termination=termination_reason or "completed",
            tool_calls=self.state.tool_call_count,
            llm_calls=self._reasoning_calls,
        )

    def _may_correct(self, *, feedback: str) -> bool:
        """
        Whether the model may try again after an invalid decision or a
        tool it may not use; if so, the reason is added to its context.

        max_rejected_decisions counts these corrections, not every
        reasoning call: with the default of 2, the first rejected
        decision is re-asked once with the reason, and a second one ends
        the execution with the current failure reason.
        """

        self._lifecycle.record_rejected_decision()

        if self.state.rejected_decision_count >= self.state.budget.max_rejected_decisions:
            return False

        self.extend_reasoning_context(context=(runtime_feedback(feedback),))
        return True

    def _tool_not_available_feedback(self, tool_name: str) -> str:
        # The name came from the model: repeat it only if it looks like
        # an identifier.
        named = f"'{tool_name}'" if _IDENTIFIER.match(tool_name) else "that tool"
        available = ", ".join(spec.name for spec in self._request.tool_catalog) or "none"

        return (
            f"Tool {named} is not available to you. Available tools: {available}. "
            "Use one of those, or answer from the evidence you have."
        )

    def _handle_decision(
        self,
        *,
        decision: AgentDecision,
    ) -> AgentExecutionResult:
        """Convert one validated decision into an execution result."""

        completed_at = datetime.now(UTC)
        retry_count = max(self._attempt_count - 1, 0)

        # ==============================================================
        # FINAL
        # ==============================================================

        if decision.decision_type is AgentDecisionType.FINAL:
            self._lifecycle.set_partial_response(
                decision.final_response,
            )

            return AgentExecutionResult(
                status=ExecutionStatusEnum.COMPLETED,
                termination_reason=None,
                error=None,
                partial_response=self.state.partial_response,
                decision=decision,
                action=None,
                retry_count=retry_count,
                started_at=self._started_at,
                completed_at=completed_at,
            )

        # ==============================================================
        # NEED_INPUT
        # ==============================================================

        if decision.decision_type is AgentDecisionType.NEED_INPUT:
            question = decision.user_input.question if decision.user_input is not None else ""

            self._lifecycle.set_partial_response(
                question,
            )

            self._lifecycle.user_input_required()

            return AgentExecutionResult(
                status=ExecutionStatusEnum.COMPLETED,
                termination_reason=TerminationReason.USER_INPUT_REQUIRED.value,
                error=None,
                partial_response=self.state.partial_response,
                decision=decision,
                action=None,
                retry_count=retry_count,
                started_at=self._started_at,
                completed_at=completed_at,
            )

        # ==============================================================
        # FAIL
        # ==============================================================

        if decision.decision_type is AgentDecisionType.FAIL:
            message = (
                decision.failure.message
                if decision.failure is not None
                else "Agent execution failed."
            )

            self._lifecycle.set_partial_response(
                message,
            )

            self._lifecycle.fail(
                TerminationReason.FAILED_LLM,
            )

            return AgentExecutionResult(
                status=ExecutionStatusEnum.FAILED,
                termination_reason=TerminationReason.FAILED_LLM.value,
                error=message,
                partial_response=self.state.partial_response,
                decision=decision,
                action=None,
                retry_count=retry_count,
                started_at=self._started_at,
                completed_at=completed_at,
            )

        # ==============================================================
        # TOOL_CALL
        # ==============================================================

        if decision.decision_type is AgentDecisionType.TOOL_CALL:
            tool_call = decision.tool_call

            if tool_call is None:
                self._lifecycle.fail(
                    TerminationReason.FAILED_VALIDATION,
                )

                return AgentExecutionResult(
                    status=ExecutionStatusEnum.FAILED,
                    termination_reason=TerminationReason.FAILED_VALIDATION.value,
                    error="TOOL_CALL decision is missing tool_call.",
                    partial_response=self.state.partial_response,
                    decision=decision,
                    action=None,
                    retry_count=retry_count,
                    started_at=self._started_at,
                    completed_at=completed_at,
                )

            permission = self._agent_policy_guard.check_tool(
                policy=self._policy,
                tool_name=tool_call.tool_name,
            )

            if not permission.allowed:
                self._lifecycle.fail(
                    TerminationReason.FAILED_POLICY,
                )

                return AgentExecutionResult(
                    status=ExecutionStatusEnum.FAILED,
                    termination_reason=TerminationReason.FAILED_POLICY.value,
                    error=permission.reason,
                    partial_response=self.state.partial_response,
                    decision=decision,
                    action=None,
                    retry_count=retry_count,
                    started_at=self._started_at,
                    completed_at=completed_at,
                )

            # GATED_TOOLS (email/slack sends) are tagged SEND instead of
            # the usual TOOL_CALL -- AgentContinuationService reads this
            # to decide whether to execute immediately or pause for
            # human approval. Every other tool keeps TOOL_CALL, executed
            # immediately as before.
            action = AgentActionRequestDTO(
                execution_id=self._request.context.execution_id,
                thread_id=self._request.context.thread_id,
                message_id=self._request.context.message_id,
                agent_id=self._agent_id,
                action_type=(
                    ActionTypeEnum.SEND
                    if tool_call.tool_name in GATED_TOOLS
                    else ActionTypeEnum.TOOL_CALL
                ),
                tool_name=tool_call.tool_name,
                parameters=tool_call.parameters,
                reason=decision.reason or "",
            )

            action_budget = self._lifecycle.record_action(
                self._build_action_key(action),
            )

            if not action_budget.allowed:
                self._closed = True

                return self._build_partial_result(
                    decision=decision,
                )

            return AgentExecutionResult(
                status=ExecutionStatusEnum.COMPLETED,
                termination_reason=None,
                error=None,
                partial_response=self.state.partial_response,
                decision=decision,
                action=action,
                retry_count=retry_count,
                started_at=self._started_at,
                completed_at=completed_at,
            )

        # ==============================================================
        # DELEGATE
        # ==============================================================

        if decision.decision_type is AgentDecisionType.DELEGATE:
            delegation = decision.delegation

            if delegation is None:
                self._lifecycle.fail(
                    TerminationReason.FAILED_VALIDATION,
                )

                return AgentExecutionResult(
                    status=ExecutionStatusEnum.FAILED,
                    termination_reason=TerminationReason.FAILED_VALIDATION.value,
                    error="DELEGATE decision is missing delegation.",
                    partial_response=self.state.partial_response,
                    decision=decision,
                    action=None,
                    retry_count=retry_count,
                    started_at=self._started_at,
                    completed_at=datetime.now(UTC),
                )

            permission = self._agent_policy_guard.check_delegation(
                policy=self._policy,
                target_agent_id=delegation.target_agent_id,
            )

            if not permission.allowed:
                self._lifecycle.fail(
                    TerminationReason.FAILED_POLICY,
                )

                return AgentExecutionResult(
                    status=ExecutionStatusEnum.FAILED,
                    termination_reason=TerminationReason.FAILED_POLICY.value,
                    error=permission.reason,
                    partial_response=self.state.partial_response,
                    decision=decision,
                    action=None,
                    retry_count=max(self._attempt_count - 1, 0),
                    started_at=self._started_at,
                    completed_at=datetime.now(UTC),
                )

            action = AgentActionRequestDTO(
                execution_id=self._request.context.execution_id,
                thread_id=self._request.context.thread_id,
                message_id=self._request.context.message_id,
                agent_id=self._agent_id,
                action_type=ActionTypeEnum.AGENT_CALL,
                target_agent_id=delegation.target_agent_id,
                parameters=delegation.parameters,
                reason=decision.reason or "",
            )

            action_budget = self._lifecycle.record_action(
                self._build_action_key(action),
            )

            if not action_budget.allowed:
                self._closed = True

                return self._build_partial_result(
                    decision=decision,
                )

            return AgentExecutionResult(
                status=ExecutionStatusEnum.COMPLETED,
                termination_reason=None,
                error=None,
                partial_response=self.state.partial_response,
                decision=decision,
                action=action,
                retry_count=retry_count,
                started_at=self._started_at,
                completed_at=completed_at,
            )

        # ==============================================================
        # Unsupported decision
        # ==============================================================

        self._lifecycle.fail(
            TerminationReason.FAILED_VALIDATION,
        )

        return AgentExecutionResult(
            status=ExecutionStatusEnum.FAILED,
            termination_reason=TerminationReason.FAILED_VALIDATION.value,
            error="Unsupported agent decision.",
            partial_response=self.state.partial_response,
            decision=decision,
            action=None,
            retry_count=retry_count,
            started_at=self._started_at,
            completed_at=datetime.now(UTC),
        )

    @staticmethod
    def _build_action_key(
        action: AgentActionRequestDTO,
    ) -> str:
        """
        Build a deterministic identity for repeated internal actions.

        The key intentionally excludes the human-readable reason because
        repeated-action protection is concerned with repeating the same
        executable operation, not changes in model wording.
        """

        parameters = action.parameters or {}

        try:
            serialized_parameters = json.dumps(
                parameters,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
        except (TypeError, ValueError):
            serialized_parameters = repr(parameters)

        return "|".join(
            (
                action.action_type.value,
                action.tool_name or "",
                action.target_agent_id or "",
                serialized_parameters,
            ),
        )

    def _build_partial_result(
        self,
        *,
        decision: AgentDecision | None = None,
    ) -> AgentExecutionResult:
        """Build a partial result from the current request-scoped state."""

        reason = self.state.termination_reason

        return AgentExecutionResult(
            status=ExecutionStatusEnum.PARTIAL,
            termination_reason=(reason.value if reason is not None else None),
            error=None,
            partial_response=self.state.partial_response,
            decision=decision or self._last_decision,
            action=None,
            retry_count=max(self._attempt_count - 1, 0),
            started_at=self._started_at,
            completed_at=datetime.now(UTC),
        )

    def _build_terminal_result(self) -> AgentExecutionResult:
        """Return the current terminal state without starting new work."""

        status = self.state.status

        if status is AgentExecutionStatus.COMPLETED:
            execution_status = ExecutionStatusEnum.COMPLETED
        elif status is AgentExecutionStatus.FAILED:
            execution_status = ExecutionStatusEnum.FAILED
        else:
            execution_status = ExecutionStatusEnum.PARTIAL

        reason = self.state.termination_reason

        return AgentExecutionResult(
            status=execution_status,
            termination_reason=(reason.value if reason is not None else None),
            error=None,
            partial_response=self.state.partial_response,
            decision=self._last_decision,
            action=None,
            retry_count=max(self._attempt_count - 1, 0),
            started_at=self._started_at,
            completed_at=datetime.now(UTC),
        )

    @property
    def _started_at(self) -> datetime:
        """Return the lifecycle start timestamp."""

        return self.state.started_at


class AgentExecution:
    """
    Coordinates bounded execution of one agent.

    AgentExecution itself is stateless.

    Each call to start() creates an independent
    AgentExecutionHandle containing its own request-scoped state.

    It does not execute tools or delegated agents.
    """

    def __init__(
        self,
        *,
        agent_registry: AgentRegistryProtocol,
        retry_policy: ExecutionRetryPolicy,
        retry_classifier: RetryClassifier,
        decision_validator: AgentDecisionValidator,
        agent_policy_provider: AgentPolicyProvider,
        agent_policy_guard: AgentPolicyGuard,
        tool_registry: ToolRegistryProtocol,
        agent_budget: AgentExecutionBudget | None = None,
    ) -> None:
        self._agent_registry = agent_registry
        self._tool_registry = tool_registry
        self._retry_policy = retry_policy
        self._retry_classifier = retry_classifier
        self._decision_validator = decision_validator
        self._agent_policy_provider = agent_policy_provider
        self._agent_policy_guard = agent_policy_guard

        self._agent_budget = agent_budget or AgentExecutionBudget()

        self._budget_guard = BudgetGuard(
            self._agent_budget,
        )
        self._terminator = AgentTerminator()

    async def start(
        self,
        *,
        agent_id: str,
        request: AgentRequestDTO,
        reasoning_context: tuple[
            RetrievedContentDTO,
            ...,
        ] = (),
    ) -> AgentExecutionHandle:
        """
        Create a request-scoped agent execution handle.

        No mutable execution state is stored on AgentExecution.
        """

        agent = self._agent_registry.resolve(
            key=agent_id,
        )

        policy = await self._agent_policy_provider.get_policy(
            agent_id=agent_id,
        )

        # The agent is told exactly the tools its policy allows, with
        # their parameter schemas, so it doesn't have to guess names.
        request = replace(
            request,
            tool_catalog=self._tool_registry.describe(
                names=policy.allowed_tools,
            ),
        )

        started_at = datetime.now(UTC)

        state = AgentState(
            budget=self._agent_budget,
            started_at=started_at,
        )

        lifecycle = AgentLifecycle(
            state=state,
            guard=self._budget_guard,
            terminator=self._terminator,
        )

        return AgentExecutionHandle(
            agent=agent,
            agent_id=agent_id,
            request=request,
            policy=policy,
            lifecycle=lifecycle,
            retry_classifier=self._retry_classifier,
            retry_policy=self._retry_policy,
            max_attempts=self._retry_policy.max_attempts,
            decision_validator=self._decision_validator,
            agent_policy_guard=self._agent_policy_guard,
            reasoning_context=reasoning_context,
        )

    async def execute(
        self,
        *,
        agent_id: str,
        request: AgentRequestDTO,
        reasoning_context: tuple[
            RetrievedContentDTO,
            ...,
        ] = (),
    ) -> AgentExecutionResult:
        """
        Execute one bounded agent request.

        This compatibility API creates a request-scoped handle and
        performs exactly one reasoning cycle.
        """

        execution = await self.start(
            agent_id=agent_id,
            request=request,
            reasoning_context=reasoning_context,
        )

        return await execution.reason()
