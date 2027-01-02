from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentic.agents.runtime.lifecycle.state import AgentState


class AgentExecutionStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TerminationReason(StrEnum):
    COMPLETED = "completed"

    PARTIAL_MAX_ITERATIONS = "partial_max_iterations"
    PARTIAL_MAX_TOOL_CALLS = "partial_max_tool_calls"
    PARTIAL_MAX_AGENT_HOPS = "partial_max_agent_hops"
    PARTIAL_MAX_TOTAL_STEPS = "partial_max_total_steps"
    PARTIAL_MAX_DECISIONS = "partial_max_decisions"

    PARTIAL_MAX_EVIDENCE_ITEMS = "partial_max_evidence_items"
    PARTIAL_MAX_CONTEXT_ITEMS = "partial_max_context_items"
    PARTIAL_MAX_TOOL_RESULTS = "partial_max_tool_results"

    PARTIAL_TIMEOUT = "partial_timeout"
    PARTIAL_REPEATED_ACTION = "partial_repeated_action"
    PARTIAL_REJECTED_DECISION_LIMIT = "partial_rejected_decision_limit"
    PARTIAL_NO_PROGRESS = "partial_no_progress"

    # A FINAL answer failed the answer-quality gate and no budget or new
    # decision was left to improve it; the answer is replaced (S5).
    QUALITY_GATE_EXHAUSTED = "quality_gate_exhausted"
    # Evidence is required (A1) but retrieval found none, so no answer
    # could be grounded.
    NO_EVIDENCE = "no_evidence"
    # A tool call was sent but not answered, so it may have taken effect.
    # Not FAILED_TOOL: the step must end here, never be tried again, and the
    # user must be told to check.
    OUTCOME_UNKNOWN = "outcome_unknown"
    # The agent drafted another message to someone this turn already wrote to,
    # in place of the one the user approved. Nothing more is sent.
    ALREADY_SENT = "already_sent"

    FAILED_TOOL = "failed_tool"
    FAILED_LLM = "failed_llm"
    FAILED_VALIDATION = "failed_validation"
    FAILED_POLICY = "failed_policy"

    USER_INPUT_REQUIRED = "user_input_required"
    CANCELLED = "cancelled"


# Reasons the answer gate applies when it replaces the response with a
# fixed sentence; they may relabel an existing PARTIAL stop.
GATE_REPLACEMENT_REASONS = frozenset(
    {TerminationReason.QUALITY_GATE_EXHAUSTED, TerminationReason.NO_EVIDENCE}
)

# Shown when the turn clock expires before a FINAL answer is accepted.
# Fixed text, like the quality-gate messages: the model may have proposed
# another tool call, but that call is not run once the clock is up.
TURN_TIMED_OUT_MESSAGE = (
    "I ran out of time while gathering sources for this question, so I "
    "can't give a grounded answer. Please try again."
)

PROVIDER_LIMIT_MESSAGE = (
    "This request is larger than the model provider allows, so I couldn't "
    "finish it. Please ask a shorter question or start a new conversation."
)

PROVIDER_UNAVAILABLE_MESSAGE = (
    "The model provider is unavailable right now, so I couldn't finish "
    "this answer. Please try again."
)

PROVIDER_RATE_LIMITED_MESSAGE = (
    "The model provider's usage limit was reached, so I couldn't finish this "
    "answer. Please try again in a minute."
)

PROVIDER_TIMEOUT_MESSAGE = (
    "The model provider took too long to respond, so I couldn't finish this "
    "answer. Please try again."
)

FAILED_LLM_MESSAGE = "The model couldn't produce an answer for this question. Please try again."

# ClientOutputTruncatedError: the answer hit the model's output cap. Asking
# again gets the same cut-off answer; a shorter request is what helps.
OUTPUT_TRUNCATED_MESSAGE = (
    "The response was too long and got cut off. Try asking for a shorter "
    "draft or one section at a time."
)


TERMINATION_MESSAGES: dict[TerminationReason, str] = {
    TerminationReason.COMPLETED: "",
    TerminationReason.PARTIAL_MAX_ITERATIONS: "I stopped because this question took too many steps. Please narrow it and try again.",
    TerminationReason.PARTIAL_MAX_TOOL_CALLS: "I stopped because I had already used every search this turn allows.",
    TerminationReason.PARTIAL_MAX_AGENT_HOPS: "I stopped because the question was handed between agents too many times.",
    TerminationReason.PARTIAL_MAX_TOTAL_STEPS: "I stopped because this turn reached its step limit.",
    TerminationReason.PARTIAL_MAX_DECISIONS: "I stopped because this turn reached its decision limit.",
    TerminationReason.PARTIAL_MAX_EVIDENCE_ITEMS: "I stopped because the retrieved material no longer fits in this turn.",
    TerminationReason.PARTIAL_MAX_CONTEXT_ITEMS: "I stopped because the working context for this turn is full.",
    TerminationReason.PARTIAL_MAX_TOOL_RESULTS: "I stopped because this turn already has as many tool results as it can keep.",
    TerminationReason.PARTIAL_TIMEOUT: TURN_TIMED_OUT_MESSAGE,
    TerminationReason.PARTIAL_REPEATED_ACTION: "I stopped because the same step was repeating without new information.",
    TerminationReason.PARTIAL_REJECTED_DECISION_LIMIT: "I stopped because several proposed steps were rejected.",
    TerminationReason.PARTIAL_NO_PROGRESS: "I stopped because further steps were not adding anything new.",
    TerminationReason.QUALITY_GATE_EXHAUSTED: "I couldn't verify that answer against the sources I found.",
    TerminationReason.NO_EVIDENCE: "I couldn't find this in the indexed library, so I don't have a sourced answer.",
    TerminationReason.OUTCOME_UNKNOWN: (
        "I sent this request but got no confirmation, so I can't tell whether it went "
        "through. It may already have been completed. Please check before trying again."
    ),
    TerminationReason.ALREADY_SENT: "This message was already sent, so I did not send another one.",
    TerminationReason.FAILED_TOOL: "A tool I needed for this answer failed. Please try again.",
    TerminationReason.FAILED_LLM: FAILED_LLM_MESSAGE,
    TerminationReason.FAILED_VALIDATION: "I couldn't turn the model's reply into a valid next step. Please try again.",
    TerminationReason.FAILED_POLICY: "I can't take that step with the access this request has.",
    TerminationReason.USER_INPUT_REQUIRED: "I need a bit more from you before I can answer.",
    TerminationReason.CANCELLED: "This answer was cancelled before it finished.",
}


def message_for(reason: TerminationReason) -> str:
    """The user-facing sentence for one termination reason."""

    return TERMINATION_MESSAGES[reason]


class AgentTerminator:
    """
    Applies terminal status to one execution state.

    AgentTerminator is stateless and never retains AgentState.
    """

    @staticmethod
    def _terminal(state: AgentState) -> bool:
        return state.status is not AgentExecutionStatus.RUNNING

    def complete(
        self,
        *,
        state: AgentState,
    ) -> AgentState:
        if self._terminal(state):
            return state
        state.status = AgentExecutionStatus.COMPLETED
        state.termination_reason = TerminationReason.COMPLETED
        return state

    def partial(
        self,
        *,
        state: AgentState,
        reason: TerminationReason,
    ) -> AgentState:
        if self._terminal(state):
            # Status never changes once terminal. The one exception is
            # the reason of a PARTIAL stop whose text the answer gate
            # then replaced (S5/A1): the replacement reason says why the
            # user sees the fixed sentence, so it wins over the budget
            # stop that ended the retry.
            if state.status is AgentExecutionStatus.PARTIAL and reason in GATE_REPLACEMENT_REASONS:
                state.termination_reason = reason
            return state
        state.status = AgentExecutionStatus.PARTIAL
        state.termination_reason = reason
        return state

    def fail(
        self,
        *,
        state: AgentState,
        reason: TerminationReason,
    ) -> AgentState:
        if self._terminal(state):
            return state
        state.status = AgentExecutionStatus.FAILED
        state.termination_reason = reason
        return state

    def cancel(
        self,
        *,
        state: AgentState,
    ) -> AgentState:
        if self._terminal(state):
            return state
        state.status = AgentExecutionStatus.CANCELLED
        state.termination_reason = TerminationReason.CANCELLED
        return state

    def user_input_required(
        self,
        *,
        state: AgentState,
    ) -> AgentState:
        if self._terminal(state):
            return state
        state.status = AgentExecutionStatus.PARTIAL
        state.termination_reason = TerminationReason.USER_INPUT_REQUIRED
        return state
