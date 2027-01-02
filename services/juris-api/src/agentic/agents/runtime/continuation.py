"""
Agent continuation after internal agent actions.

This module owns the deterministic continuation loop around
AgentExecutionHandle.

AgentExecution reasons.
ToolExecutionService executes tools.
TerminationReason enumerates possible reasons for agent termination.
CollaborationBus mediates agent delegation.
This service coordinates the two.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from agentic.agents.base import AnswerStyle, UnfinishedAnswer
from agentic.agents.prompts.step_task import render_step_task
from agentic.agents.runtime.decision_metrics import record_rejection
from agentic.agents.runtime.execution import (
    AgentExecutionHandle,
    AgentExecutionResult,
)
from agentic.agents.runtime.feedback import (
    CORRECTIVE_RETRIEVAL_FEEDBACK,
    EVALUATION_FEEDBACK,
    is_feedback,
    runtime_feedback,
)
from agentic.agents.runtime.lifecycle.termination import (
    TURN_TIMED_OUT_MESSAGE,
    AgentExecutionStatus,
    TerminationReason,
    message_for,
)
from agentic.agents.runtime.replay import saved_since_2, saved_step, step_name
from agentic.agents.runtime.statutes import StatuteProblem, check_statutes, retry_reference
from agentic.collaboration.bus import CollaborationBus
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.evaluation.answer import (
    AnswerEvaluationResult,
    AnswerEvaluationSummary,
    AnswerEvaluator,
    AnswerQualityPolicy,
    GroundednessResult,
)
from agentic.evaluation.cut_off import CutOffSignal, find_cut_off, find_short_list
from agentic.evaluation.evidence_coverage import EvidenceCoverageJudge
from agentic.policy.guard import AgentPolicyGuard
from agentic.tools.messaging.describe import MessageDescriber
from agentic.tools.messaging.draft import not_prepared_text
from agentic.tools.messaging.recipients import recipients_of
from agentic.tools.result import ALREADY_SENT_KEY, OUTCOME_UNKNOWN_KEY, ToolResult
from agentic.tools.retrieval import NON_EVIDENCE_CONTENT
from agentic.tools.runtime.invocation import ToolExecutionService
from agentic.tools.runtime.result_converter import ToolResultConverter
from core.dto.agent_action import (
    INTERRUPT_MESSAGE_ID_KEY,
    AgentActionRequestDTO,
    SentCallDTO,
)
from core.dto.tool import RetrievedContentDTO
from core.enums import (
    ActionTypeEnum,
    AnswerBasisEnum,
    AnswerCompletenessEnum,
    ExecutionStatusEnum,
    IntentEnum,
    MessageRoleEnum,
    RetrievalSourceEnum,
)
from core.exceptions.registry import ToolNotFoundError
from core.models.message import AgentMessageSchema
from core.request_context import acting_agent
from core.stream_events import publish_draft, publish_progress
from core.utils.canonical_json import call_hash, canonical_json

if TYPE_CHECKING:
    # Deferred: application/services/compliance_log.py never needs to
    # be imported at runtime here -- this module only calls methods on
    # an already-constructed writer instance (duck typing), and a real
    # runtime import would run the wrong direction against this
    # project's layering (application/ depends on agentic/, not the
    # reverse -- application.services.chat already imports from
    # agentic.orchestration.orchestrator).
    from application.services.compliance_log import StandaloneComplianceLogWriter

logger = get_logger(__name__)


# What the model gets instead of a second approval for the same message.
ALREADY_SENT_NOTE = (
    "Not repeated: this message was already approved and sent earlier in this turn, "
    "as drafted or as the user edited it. Do not send it again. Finish your answer "
    "now and tell the user that it was sent."
)


# Next to a send's result when the user changed the draft before approving it.
EDITED_NOTE = (
    "The user edited the message before approving it. What was sent is in the reference "
    "material; it replaces your draft."
)

# The answer when a decision reached a message the agent had worded differently
# in the meantime, and the turn had already sent one to the same recipient.
SENT_BEFORE_MESSAGE = (
    "Your {message} was already sent. I then drafted a different version of it, "
    "which I did not send. Ask me again if you want to send another one."
)
MAY_BE_SENT_MESSAGE = (
    "Your {message} may already have been sent: I got no confirmation. I did not "
    "send anything else. Please check whether it arrived before trying again."
)

# ToolResult.execution_metadata: end the step with this answer.
_END_WITH_KEY = "end_with"
# Next to it: the call (call_hash) that answer is about.
_ENDS_ABOUT_KEY = "ends_about"

# The saved steps of this module (replay.py: raise SAVED_STEPS when they change).
_RUN_TOOL_STEP = "run_tool"
_READ_SENT_STEP = "read_sent_calls"
_READ_CONFLICT_STEP = "read_sent_to_recipient"
_LIBRARY_STEP = "library_available"
_SEARCH_STEP = "search_library"
_COVERAGE_STEP = "judge_coverage"
_JUDGE_STEP = "judge_answer"


class SentCalls(Protocol):
    """
    The gated calls of a turn that were sent or may have been
    (application/services/sent_calls.py).
    """

    async def __call__(self, *, thread_id: str, user_id: str) -> list[SentCallDTO]: ...


@dataclass(slots=True)
class _Proposals:
    """The gated calls one step has proposed, and which of them were decided."""

    count: int = 0
    answered: set[str] = field(default_factory=set)
    # The last draft, if the tool's rules refused it: nothing was proposed since.
    refused: ToolResult | None = None


# Ends of a turn whose own text says what happened, whatever became of a draft.
_EXPLAINED_ENDS = frozenset(
    {
        TerminationReason.COMPLETED,
        TerminationReason.PARTIAL_TIMEOUT,
        TerminationReason.OUTCOME_UNKNOWN,
        TerminationReason.ALREADY_SENT,
        TerminationReason.FAILED_LLM,
        TerminationReason.USER_INPUT_REQUIRED,
        TerminationReason.CANCELLED,
    }
)


# Broadened relative to RetrieverTool's own default (top_k=5) for a
# corrective retry -- a fresh attempt at more evidence should cast a
# wider net than the original call already did. Not empirically
# tuned; a reasonable, easily-adjusted starting point.
CORRECTIVE_RETRIEVAL_TOP_K = 8

# Returned in place of a FINAL answer that failed the answer-quality gate
# when nothing is left to improve it (S5). Fixed text, never the rejected
# answer: for legal output an unverified answer must not reach the user.
UNVERIFIED_ANSWER_MESSAGE = (
    "I couldn't verify an answer to this question against the available "
    "sources, so I'm not giving one. Try rephrasing the question or naming "
    "the specific act or section you're asking about."
)

# Returned in place of a FINAL answer when evidence is required (A1) but
# retrieval found none to ground it in.
NO_SOURCES_ANSWER_MESSAGE = (
    "I couldn't find any sources in the available legal documents that "
    "address this question, so I can't give a grounded answer. Try "
    "rephrasing the question or naming the specific act or section."
)

# The sentences that used to start a general-knowledge answer. The answer
# text no longer carries one: it is marked by metadata answer_basis
# (AnswerBasisEnum.GENERAL_KNOWLEDGE) and clients show the label. Kept so
# _strip_label removes them if a model still writes one; clients strip
# them from answers stored before the change.
GENERAL_KNOWLEDGE_LABEL = (
    "Not found in the indexed library; this is general information, not a cited source."
)
# The label with RAG_ENABLED=false (config/features.py): the library
# was not searched, so "not found" would be untrue.
LIBRARY_DISABLED_LABEL = (
    "Document search isn't enabled in this deployment; this answer is general "
    "information, not a cited source."
)
_LABELS = (GENERAL_KNOWLEDGE_LABEL, LIBRARY_DISABLED_LABEL)

_SEARCH_TOOLS = frozenset({"retriever", "web_research"})

# Added to the agent's context when the seed retrieval found nothing that
# addresses the question (a runtime note: never evidence, never cited).
LIBRARY_MISS_NOTE = (
    "The indexed document library was searched for this question and has "
    "no material on it. Do not search the library again for it. If the "
    "question asks for well-established legal information, answer it "
    "directly from general knowledge with a FINAL decision, without citing "
    "sources, documents or section text you have not been shown; the "
    "answer will be labeled as general information. If you can't answer "
    "reliably, say so."
)

# LIBRARY_MISS_NOTE's counterpart with RAG_ENABLED=false: nothing was
# searched, and there is no library tool to call.
LIBRARY_DISABLED_NOTE = (
    "Document search isn't enabled in this deployment, so there is no indexed "
    "library to search for this question. If the question asks for well-established "
    "legal information, answer it directly from general knowledge with a "
    "FINAL decision, without citing sources, documents or section text you "
    "have not been shown; the answer will be labeled as general information. "
    "If you can't answer reliably, say so."
)

# Marks of a cited source in a general-knowledge answer: bracketed
# references, a sources list, chunk ids or relevance scores copied from
# retrieval, or claims to have read the library.
_SOURCE_MARKS = (
    r"\[\s*\d+\s*\]"
    r"|\[\s*source"
    r"|\bsources?\s*:"
    r"|\bkchn_[0-9a-f]+"
    r"|\(relevance="
    r"|\baccording to the (?:retrieved|indexed|provided) "
    r"|\bin the (?:retrieved|indexed) (?:documents?|library|passages?)"
    # A claim about the user's own upload is never general knowledge.
    r"|\b(?:uploaded|attached)\s+(?:document|file|lease|contract|agreement|pdf)"
)
# Statute-style pinpoints (section/clause/rule numbers) are library
# citations in an answer: on a library miss nothing supports them. Not in a
# drafted document, whose own clauses, rules and paragraphs are numbered;
# the statutes a draft names are checked against the curated list instead
# (statutes.check_statutes, JA-125).
_PINPOINT = r"|\b(?:section|sec\.|s\.|clause|rule|regulation)\s*\d+"

_CITATION_PATTERN = re.compile(_SOURCE_MARKS + _PINPOINT, re.IGNORECASE)
_DRAFT_CITATION_PATTERN = re.compile(_SOURCE_MARKS, re.IGNORECASE)

# Appended to the library-miss note when the plan is DRAFTING (JA-125).
DRAFTING_NOTE = (
    "This request is to draft a document. Write the complete document, with "
    "numbered clauses or paragraphs. Where the document relies on a statute, "
    'name it by its full short title and year (for example "Section 106 of '
    'the Transfer of Property Act, 1882"), and name only statutes and '
    "sections you are certain exist. Do not add bracketed references, a "
    "sources list, or anything about documents or a library you were shown."
)


def _citation_mark(text: str, *, drafting: bool = False) -> str | None:
    """The first mark of a cited source in ``text``, or None."""

    pattern = _DRAFT_CITATION_PATTERN if drafting else _CITATION_PATTERN
    match = pattern.search(text)
    return match.group(0) if match else None


def _cites_sources(text: str, *, drafting: bool = False) -> bool:
    return _citation_mark(text, drafting=drafting) is not None


def _is_drafting(handle: AgentExecutionHandle) -> bool:
    """Whether this step drafts a document (the plan's DRAFTING intent)."""

    metadata = getattr(handle.request, "metadata", None) or {}
    return metadata.get("intent") == IntentEnum.DRAFTING.value


def _strip_label(text: str) -> str:
    """The draft without either general-knowledge label, wherever the model put it."""

    for label in _LABELS:
        text = text.replace(label, "")
    return text.strip()


# RetrieverTool's own default; the seed is a normal first retrieval, not
# a broadened corrective one (CORRECTIVE_RETRIEVAL_TOP_K).
SEED_RETRIEVAL_TOP_K = 5


@dataclass(slots=True, frozen=True)
class _GateOutcome:
    """_gate_general_knowledge's verdict: the summary when accepted, and
    the statute problem when that is why a draft was rejected."""

    summary: AnswerEvaluationSummary | None
    statute_problem: StatuteProblem | None = None


@dataclass(slots=True, frozen=True)
class AgentContinuationResult:
    """
    Result of one complete agent continuation sequence.
    """

    result: AgentExecutionResult
    action: AgentActionRequestDTO | None = None
    tool_results: tuple[ToolResult, ...] = ()
    # Populated for a FINAL decision _gate_final accepted
    # (verified=True) or rejected and replaced (verified=False) -- see
    # AnswerEvaluationSummary's docstring.
    evaluation_summary: AnswerEvaluationSummary | None = None
    # The gated calls (call_hash) whose outcome the user learns from this
    # result: the agent answered knowing it, or the fixed text says it.
    reported_calls: tuple[str, ...] = ()


class AgentContinuationService:
    """
    Continue one request-scoped agent execution after internal actions.

    Responsibilities:
        - inspect the agent decision
        - execute TOOL_CALL actions
        - mediate DELEGATE actions through CollaborationBus
        - retain tool results
        - feed tool/delegation results back into the same agent handle
        - request the next bounded reasoning slice
        - stop only on an explicit terminal decision

    This service does not:
        - build LangGraph graphs
        - perform planning
        - own agent lifecycle state
        - mutate global state
        - perform business-action approval
    """

    def __init__(
        self,
        *,
        tool_execution_service: ToolExecutionService,
        collaboration_bus: CollaborationBus,
        answer_evaluator: AnswerEvaluator,
        answer_quality_policy: AnswerQualityPolicy,
        agent_policy_guard: AgentPolicyGuard,
        compliance_log: StandaloneComplianceLogWriter,
        no_evidence_tool_steps: int = 2,
        evidence_coverage_judge: EvidenceCoverageJudge | None = None,
        library_available: bool | Callable[[], bool] = True,
        sent_calls: SentCalls | None = None,
        describe_message: MessageDescriber | None = None,
    ) -> None:
        if no_evidence_tool_steps < 1:
            raise ValueError("no_evidence_tool_steps must be at least 1.")
        self._tool_execution_service = tool_execution_service
        # None (tests): a repeated send is proposed like any other.
        self._sent_calls = sent_calls
        # None (tests): messages are named without their subject.
        self._describe_message = describe_message or MessageDescriber()
        self._collaboration_bus = collaboration_bus
        self._answer_evaluator = answer_evaluator
        self._answer_quality_policy = answer_quality_policy
        self._agent_policy_guard = agent_policy_guard
        self._compliance_log = compliance_log
        self._no_evidence_tool_steps = no_evidence_tool_steps
        self._evidence_coverage_judge = evidence_coverage_judge
        # False with RAG_ENABLED=false (config/features.py, wired in
        # wiring/factories/executor.py): there is no indexed library and no
        # embedding model. Every question is then a library miss from the
        # start (no seed retrieval, no coverage judge), and an answer whose
        # relevance can't be scored is accepted marked verified=False
        # instead of replaced with "couldn't verify"; the citation check
        # on general-knowledge answers still applies.
        # A callable is read per turn (wiring: rag.enabled from the turn's
        # runtime config); a bool is fixed (tests).
        self._library_available_fn: Callable[[], bool] = (
            library_available if callable(library_available) else (lambda: library_available)
        )

    async def execute(
        self,
        *,
        handle: AgentExecutionHandle,
        initial_result: AgentExecutionResult,
    ) -> AgentContinuationResult:
        """
        Continue an agent execution until it reaches a terminal result
        or produces a non-internal action for the outer execution layer.
        """

        proposals = _Proposals()
        result = await self._continue(
            handle=handle, initial_result=initial_result, proposals=proposals
        )
        refused, state = proposals.refused, handle.lifecycle.state
        if (
            refused is None
            or state.status is AgentExecutionStatus.RUNNING
            or state.termination_reason in _EXPLAINED_ENDS
        ):
            return result

        # The agent gave up on a message it couldn't draft. "The same step was
        # repeating" would not tell the user what to change.
        handle.lifecycle.set_partial_response(
            not_prepared_text(
                refused.tool_name, refused.execution_metadata.get("rejected_parameters", ())
            )
        )
        return replace(result, result=handle.terminal_result())

    async def _continue(
        self,
        *,
        handle: AgentExecutionHandle,
        initial_result: AgentExecutionResult,
        proposals: _Proposals,
    ) -> AgentContinuationResult:
        result = initial_result
        tool_results: list[ToolResult] = []
        # Consecutive search-tool steps (retriever, web_research) that
        # found nothing usable. The seed retrieval is not counted: its
        # miss is decided before the first reasoning call (library_miss).
        empty_retrievals = 0

        while True:
            # A reasoning call can return after the turn clock has
            # already expired (begin_decision checks the clock after
            # the call). The decision is then a TOOL_CALL with no
            # action, because _handle_decision never ran. Leaving that
            # as an empty stop makes the orchestrator report a generic
            # tool failure. A FINAL still goes through _gate_final,
            # which replaces an unverified answer on its own.
            if (
                handle.lifecycle.state.status is not AgentExecutionStatus.RUNNING
                and handle.lifecycle.state.termination_reason is TerminationReason.PARTIAL_TIMEOUT
                and (
                    result.decision is None
                    or result.decision.decision_type is not AgentDecisionType.FINAL
                )
            ):
                self._answer_if_timed_out(handle)
                return AgentContinuationResult(
                    result=handle.terminal_result(),
                    tool_results=tuple(tool_results),
                )

            decision = result.decision

            if decision is None:
                return AgentContinuationResult(
                    result=result,
                    tool_results=tuple(tool_results),
                )

            if decision.decision_type is AgentDecisionType.TOOL_CALL:
                action = result.action

                if action is None or action.tool_name is None:
                    return AgentContinuationResult(
                        result=result,
                        tool_results=tuple(tool_results),
                    )

                step_budget = handle.lifecycle.begin_step()

                if not step_budget.allowed:
                    self._answer_if_timed_out(handle)
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                if action.action_type is ActionTypeEnum.SEND:
                    tool_result = await self._execute_gated_tool(
                        handle=handle,
                        action=action,
                        proposals=proposals,
                    )
                else:
                    tool_result = await self._execute_tool(
                        handle=handle,
                        action=action,
                    )

                if tool_result.execution_metadata.get(OUTCOME_UNKNOWN_KEY):
                    # It may have run: no further reasoning, or the model
                    # could propose the same call again. Before any budget
                    # check, so nothing else can replace the message.
                    handle.lifecycle.set_partial_response(
                        tool_result.execution_metadata.get(_END_WITH_KEY)
                        or message_for(TerminationReason.OUTCOME_UNKNOWN)
                    )
                    handle.lifecycle.partial(TerminationReason.OUTCOME_UNKNOWN)

                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=(*tool_results, tool_result),
                        reported_calls=self._ends_about(action, tool_result),
                    )

                if _END_WITH_KEY in tool_result.execution_metadata:
                    handle.lifecycle.set_partial_response(
                        tool_result.execution_metadata[_END_WITH_KEY]
                    )
                    handle.lifecycle.partial(TerminationReason.ALREADY_SENT)

                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=(*tool_results, tool_result),
                        reported_calls=self._ends_about(action, tool_result),
                    )

                # Retain the tool result only after the lifecycle confirms
                # that another retained tool-result record is available.
                # This keeps the in-memory continuation result bounded by
                # max_tool_result_records.
                tool_result_budget = handle.lifecycle.record_tool_result()

                if not tool_result_budget.allowed:
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                tool_results.append(tool_result)

                if not tool_result.success:
                    if tool_result.execution_metadata.get("error_type") == "InvalidParameters":
                        record_rejection(
                            agent_id=handle.agent_id,
                            execution_id=handle.request.context.execution_id,
                            attempt=handle.attempt_count,
                            cause="tool_params_rejected",
                            tool_name=tool_result.tool_name,
                            rejected_parameters=tool_result.execution_metadata.get(
                                "rejected_parameters", ()
                            ),
                            plan_arguments=handle.request.arguments,
                        )

                    if tool_result.execution_metadata.get("budget_exceeded"):
                        return AgentContinuationResult(
                            result=handle.terminal_result(),
                            tool_results=tuple(tool_results),
                        )

                    if self._retry_after_tool_failure(
                        handle=handle,
                        tool_result=tool_result,
                    ):
                        result = await handle.reason()
                        continue

                    handle.lifecycle.fail(
                        TerminationReason.FAILED_TOOL,
                    )

                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                context = ToolResultConverter.to_reasoning_context(
                    result=tool_result,
                )

                if not self._record_reasoning_context(
                    handle=handle,
                    context=context,
                ):
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                if not self._record_progress(
                    handle=handle,
                    context=context,
                ):
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                if self._search_found_nothing(tool_result):
                    empty_retrievals += 1
                elif tool_result.tool_name in _SEARCH_TOOLS:
                    empty_retrievals = 0

                if empty_retrievals >= self._no_evidence_tool_steps:
                    # Stop searching: more searches of the same library
                    # won't find what the last ones didn't. Answer once
                    # (labeled general knowledge, or the no-sources reply).
                    logger.info(
                        "No evidence after consecutive searches; answering without the library.",
                        extra={
                            "operation": "no_evidence_exit",
                            "execution_id": handle.request.context.execution_id,
                            "empty_search_steps": empty_retrievals,
                        },
                    )
                    return await self.answer_without_library(
                        handle=handle,
                        tool_results=tuple(tool_results),
                    )

                result = await handle.reason()
                continue

            if decision.decision_type is AgentDecisionType.DELEGATE:
                action = result.action

                if action is None or not action.is_agent_call:
                    return AgentContinuationResult(
                        result=result,
                        tool_results=tuple(tool_results),
                    )

                step_budget = handle.lifecycle.begin_step()

                if not step_budget.allowed:
                    self._answer_if_timed_out(handle)
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                delegation_result = await self._delegate(
                    handle=handle,
                    action=action,
                )

                if delegation_result is None:
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                context = self._delegation_to_reasoning_context(
                    action=action,
                    result=delegation_result,
                )

                if not self._record_reasoning_context(
                    handle=handle,
                    context=context,
                ):
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                if not self._record_progress(
                    handle=handle,
                    context=context,
                ):
                    return AgentContinuationResult(
                        result=handle.terminal_result(),
                        tool_results=tuple(tool_results),
                    )

                result = await handle.reason()
                continue

            if decision.decision_type is AgentDecisionType.FINAL:
                gated, evaluation_summary = await self._gate_final(
                    handle=handle,
                    result=result,
                )
                if gated is None:
                    handle.lifecycle.complete()
                if gated is not None:
                    if evaluation_summary is not None:
                        # The gate gave up and replaced the answer: stop
                        # here, never re-gate it (S5).
                        return AgentContinuationResult(
                            result=gated,
                            tool_results=tuple(tool_results),
                            evaluation_summary=evaluation_summary,
                        )
                    result = gated
                    continue
                return AgentContinuationResult(
                    result=result,
                    action=result.action,
                    tool_results=tuple(tool_results),
                    evaluation_summary=evaluation_summary,
                    reported_calls=tuple(sorted(proposals.answered)),
                )

            return AgentContinuationResult(
                result=result,
                action=result.action,
                tool_results=tuple(tool_results),
                # NEED_INPUT: the agent's own question to the user.
                reported_calls=tuple(sorted(proposals.answered)),
            )

    @staticmethod
    def _ends_about(action: AgentActionRequestDTO, tool_result: ToolResult) -> tuple[str, ...]:
        """The call that the fixed text ending the step is about."""

        about = tool_result.execution_metadata.get(_ENDS_ABOUT_KEY)
        return (about or call_hash(action.tool_name or "", action.parameters),)

    @staticmethod
    def _answer_if_timed_out(handle: AgentExecutionHandle) -> None:
        """
        Put a user-facing sentence on a turn the clock ended.

        begin_decision can expire the turn after the model has already
        answered, and before any partial text was stored. Without this
        the graph node has nothing to map and the chat falls through to
        the generic execution-failed string.
        """

        state = handle.lifecycle.state
        if state.termination_reason is not TerminationReason.PARTIAL_TIMEOUT:
            return
        if state.partial_response:
            return

        context = handle.request.context
        logger.warning(
            "Turn clock expired before a final answer.",
            extra={
                "operation": "agent_lifecycle_timeout",
                "execution_id": context.execution_id,
                "thread_id": context.thread_id,
                "request_id": context.request_id,
                "lifecycle_status": state.status.value,
                "termination_reason": state.termination_reason.value,
            },
        )
        handle.lifecycle.set_partial_response(TURN_TIMED_OUT_MESSAGE)

    def _retry_after_tool_failure(
        self,
        *,
        handle: AgentExecutionHandle,
        tool_result: ToolResult,
    ) -> bool:
        """
        Tell the model why its tool call failed so it can correct it, and
        return whether it may reason again.

        The error is ToolExecutionService's sanitized message (fields and
        constraints only). Retrying is bounded by the lifecycle's
        no-progress budget -- the same failure repeating is no progress --
        on top of the tool-call and repeated-action budgets every call
        already goes through. A call a human reviewer rejected is not
        retried: the model would just propose it again.
        """

        if "approval_decision" in tool_result.execution_metadata:
            return False

        # The note is the runtime's own text; the tool's error message is
        # a reference fragment (USER role, review S6).
        feedback = runtime_feedback(
            f"Your call to tool '{tool_result.tool_name}' failed; see reference "
            "material. Correct the call, use a different tool, or answer from "
            "the evidence you have.",
            reference=(
                f"Error from tool '{tool_result.tool_name}': "
                f"{tool_result.error or 'the tool returned an error.'}"
            ),
        )

        if not self._record_progress(handle=handle, context=(feedback,)):
            return False

        handle.extend_reasoning_context(context=(feedback,))
        return True

    async def _execute_gated_tool(
        self,
        *,
        handle: AgentExecutionHandle,
        action: AgentActionRequestDTO,
        proposals: _Proposals,
    ) -> ToolResult:
        """
        Pause for human approval instead of executing a GATED_TOOLS
        (email/slack send) TOOL_CALL directly.

        Calls LangGraph's interrupt() with a plain, JSON-serializable
        dict describing the proposed action -- not the AgentActionRequestDTO
        itself, since the checkpointer's msgpack serializer only accepts
        registered/primitive types (a dataclass round-trips today via a
        pickle fallback LangGraph warns is being removed).

        On the pausing call, interrupt() never returns -- it unwinds the
        whole async call stack up through LangGraph's own executor,
        which checkpoints this node's state and returns
        graph_state["__interrupt__"] to whoever called graph.ainvoke().
        See ExecutionSession._prepare_action(), which turns that payload
        into a real AgentActionRequestDTO and a persisted Approval via
        the existing ActionWorkflowService/ApprovalLifecyclePolicy path.

        On resume (a later graph.ainvoke(Command(resume=...), ...) call
        for the same thread_id -- see Executor.resume()), interrupt()
        returns the resume payload instead of pausing, and this method
        returns normally with the tool result that was actually computed
        outside the graph (the approved call, with any human edits, is
        executed by HitlResumeService through Executor.run_approved_tool()
        and stored on the AgentAction BEFORE resuming, not replayed
        inside this node -- see Executor.resume()'s docstring for why).

        LangGraph replays this WHOLE node function from the top on
        resume. The agent's decisions and its tool calls before the pause
        are saved steps (replay.py), so the replay reaches this proposal
        again without asking the model or running a tool twice.

        LangGraph hands out resume values by position, whatever they were
        given for: after a resume that broke, a retry's value can arrive at
        the next proposal. So each value names the proposal it decided
        (ProposalAnswer), and one that names another is not used: nothing
        was approved here, and the step pauses for a card of its own.
        """

        from langgraph.types import interrupt

        proposals.count += 1
        tool_name = action.tool_name or ""
        this_call = call_hash(tool_name, action.parameters)

        # Validate before pausing, so a human is only asked to approve a
        # well-formed draft; an invalid one is fed back to the model like
        # any other rejected tool call. Deterministic, so safe to repeat
        # when this node replays on resume.
        invalid = self._tool_execution_service.check_parameters(
            tool_name=action.tool_name or "",
            parameters=dict(action.parameters),
        )

        proposals.refused = invalid
        if invalid is not None:
            return invalid

        if await self._already_sent(handle=handle, action=action):
            logger.info(
                "Not proposing a send that this turn already made.",
                extra={
                    "operation": "gated_tool_already_sent",
                    "execution_id": action.execution_id,
                    "tool_name": action.tool_name,
                },
            )
            proposals.answered.add(this_call)
            # A success: after a failure the user would be told to try again.
            return ToolResult(
                tool_name=action.tool_name or "",
                success=True,
                content=ALREADY_SENT_NOTE,
                execution_metadata={ALREADY_SENT_KEY: True},
            )

        while True:
            answer = interrupt(
                {
                    "execution_id": action.execution_id,
                    "thread_id": action.thread_id,
                    INTERRUPT_MESSAGE_ID_KEY: action.message_id,
                    "agent_id": action.agent_id,
                    "action_type": action.action_type.value,
                    "actor_type": action.actor_type.value,
                    "tool_name": action.tool_name,
                    "parameters": action.parameters,
                    "reason": action.reason,
                    "proposal_number": proposals.count,
                }
            )
            decided = answer.get("proposal") or {}

            if decided.get("call_hash") == this_call and decided.get("number") in (
                proposals.count,
                None,  # stored before proposals were numbered
            ):
                proposals.answered.add(this_call)
                edited_to = decided.get("edited_to")
                if edited_to is not None and answer.get("decision") == "approved":
                    handle.extend_reasoning_context(
                        context=(
                            runtime_feedback(
                                EDITED_NOTE,
                                reference=f"The message as sent: {canonical_json(edited_to)}",
                            ),
                        )
                    )
                return self._decided_result(action=action, answer=answer)

            logger.warning(
                "A decision on another proposal reached this one; not using it.",
                extra={
                    "operation": "gated_tool_other_answer",
                    "execution_id": action.execution_id,
                    "tool_name": action.tool_name,
                    "proposal_number": proposals.count,
                    "decided_number": decided.get("number"),
                },
            )

            if decided.get("call_hash") in proposals.answered:
                # Left over from an earlier proposal, which has used it.
                continue

            # The proposal it was made on is gone: the agent's decision was
            # not saved, and it decided differently this time.
            ended = await self._already_sent_to_recipient(handle=handle, action=action)
            if ended is not None:
                return ended

    @staticmethod
    def _decided_result(*, action: AgentActionRequestDTO, answer: dict[str, Any]) -> ToolResult:
        """What the user's decision on this proposal led to."""

        if answer.get("decision") != "approved":
            return ToolResult(
                tool_name=action.tool_name or "",
                success=False,
                content="",
                evidence=(),
                execution_metadata={"approval_decision": answer.get("decision")},
                error="Action was not approved by a human reviewer.",
            )

        return ToolResult.from_dict(answer["tool_result"])

    async def _already_sent_to_recipient(
        self,
        *,
        handle: AgentExecutionHandle,
        action: AgentActionRequestDTO,
    ) -> ToolResult | None:
        """
        The end of the step if this turn already sent, or may have sent, a
        message with this tool to this recipient; None if it did not.

        A saved step: once a new card is up and approved, that message is
        itself stored as sent, and must not count against its own proposal.
        """

        if self._sent_calls is None:
            return None

        read = self._sent_calls
        tool_name = action.tool_name or ""

        async def find() -> dict[str, Any] | None:
            wanted = recipients_of(tool_name, action.parameters)
            calls = [
                call
                for call in await read(
                    thread_id=action.thread_id, user_id=handle.request.context.user_id
                )
                if call.tool_name == tool_name
                # One shared recipient is enough. Also as proposed: the user
                # may have sent it to someone else instead.
                and wanted
                & (recipients_of(tool_name, call.proposed) | recipients_of(tool_name, call.sent))
            ]
            if not calls:
                return None
            # One that may have arrived matters more: the user has to check it.
            call = next((call for call in calls if not call.confirmed), calls[0])
            return {
                "message": await self._describe_message(tool_name, call.sent),
                "confirmed": call.confirmed,
                "call_hash": call_hash(tool_name, call.proposed),
            }

        found = await saved_step(step_name(_READ_CONFLICT_STEP, handle.saved_steps), find)

        if found is None:
            return None

        logger.info(
            "Ending the step: this turn already sent to the same recipient.",
            extra={
                "operation": "gated_tool_sent_to_recipient",
                "execution_id": action.execution_id,
                "tool_name": tool_name,
                "confirmed": found["confirmed"],
            },
        )
        text = SENT_BEFORE_MESSAGE if found["confirmed"] else MAY_BE_SENT_MESSAGE
        return ToolResult(
            tool_name=tool_name,
            success=False,
            content="",
            execution_metadata={
                _END_WITH_KEY: text.format(message=found["message"]),
                _ENDS_ABOUT_KEY: found.get("call_hash"),
                **({} if found["confirmed"] else {OUTCOME_UNKNOWN_KEY: True}),
            },
        )

    async def _already_sent(
        self,
        *,
        handle: AgentExecutionHandle,
        action: AgentActionRequestDTO,
    ) -> bool:
        """
        Whether this turn already made this exact call, as the agent first
        proposed it or as the user edited it.

        Read from the stored actions, so it holds after an approval resume or
        a restart. A saved step because the node replays on resume: the call
        being resumed is stored as sent by then, and must still get its own
        result rather than count as a repeat of itself. The replay sees what
        was stored when the call was first proposed.
        """

        if self._sent_calls is None:
            return False

        read = self._sent_calls

        async def read_calls() -> list[list[str]]:
            calls = await read(thread_id=action.thread_id, user_id=handle.request.context.user_id)
            return [
                [call.tool_name, canonical_json(arguments)]
                for call in calls
                if call.confirmed
                for arguments in (call.proposed, call.sent)
            ]

        return [action.tool_name, canonical_json(action.parameters)] in await saved_step(
            step_name(_READ_SENT_STEP, handle.saved_steps), read_calls
        )

    async def _execute_tool(
        self,
        *,
        handle: AgentExecutionHandle,
        action: AgentActionRequestDTO,
    ) -> ToolResult:
        """
        Execute one tool call while enforcing the agent lifecycle budget.

        The real invocation is a saved step (replay.py): when a later
        approval pauses this turn, the replay gets the saved result
        instead of running the tool again.
        """

        budget = handle.lifecycle.begin_tool_call()

        if not budget.allowed:
            return ToolResult(
                tool_name=action.tool_name or "",
                success=False,
                content="",
                evidence=(),
                execution_metadata={
                    "budget_exceeded": True,
                    "termination_reason": (
                        budget.reason.value if budget.reason is not None else None
                    ),
                },
                error="Tool-call execution budget exceeded.",
            )

        async def run_tool() -> dict[str, Any]:
            with acting_agent(handle.agent_id):
                result = await self._tool_execution_service.execute(
                    tool_name=action.tool_name or "",
                    parameters=action.parameters,
                )

            # Inside the saved step, so a replay doesn't record the call again.
            await self._record_tool_call_compliance(
                handle=handle,
                action=action,
                result=result,
            )

            return result.to_dict()

        return ToolResult.from_dict(
            await saved_step(step_name(_RUN_TOOL_STEP, handle.saved_steps), run_tool)
        )

    async def _record_tool_call_compliance(
        self,
        *,
        handle: AgentExecutionHandle,
        action: AgentActionRequestDTO,
        result: ToolResult,
    ) -> None:
        """
        Compliance log: TOOL_CALL_EXECUTED for every tool call, plus
        RETRIEVAL_PERFORMED when the tool actually returned evidence
        (reuses ToolResultConverter -- the same RetrievedContentDTO
        conversion the reasoning-context path already applies to this
        result, not a second evidence shape).
        """

        context = handle.request.context

        if not context.request_id:
            # A resume()'d execution's AgentContextDTO is reconstructed
            # from LangGraph checkpoint state (see AgentExecutionResult
            # -- Executor.resume()) and may not carry request_id the
            # same way a fresh handle() call does (see
            # AgentContextDTO.request_id's own docstring) -- skip
            # rather than fail a real tool call over a missing
            # correlation id for what is still a known, narrow gap.
            return

        try:
            request_id = UUID(context.request_id)
        except ValueError:
            return

        await self._compliance_log.record_tool_call_executed(
            request_id=request_id,
            user_id=context.user_id,
            tenant_id=context.user_id,
            thread_id=context.thread_id,
            agent_id=action.agent_id,
            tool_name=action.tool_name or "",
            success=result.success,
        )

        # Gated on result.evidence specifically, not the converted
        # reasoning-context tuple -- ToolResultConverter falls back to
        # wrapping a tool's plain top-level content as one context
        # item when there's no explicit evidence, which would make
        # every successful non-retrieval tool call (e.g. a
        # send-email/slack action) misreported as a retrieval. Only an
        # explicit ToolEvidence list is a real retrieval signal.
        if result.success and result.evidence:
            await self._compliance_log.record_retrieval_performed(
                request_id=request_id,
                user_id=context.user_id,
                tenant_id=context.user_id,
                thread_id=context.thread_id,
                agent_id=action.agent_id,
                retrieved=ToolResultConverter.to_reasoning_context(result=result),
            )

    async def _delegate(
        self,
        *,
        handle: AgentExecutionHandle,
        action: AgentActionRequestDTO,
    ) -> object | None:
        """
        Delegate work through the collaboration bus.

        The parent execution owns the agent-hop budget.

        Delegation failures propagate to the execution layer. A budget
        denial is handled as a normal PARTIAL lifecycle termination.

        The bus handler for every agent is a DelegatedAgentRunner
        (agents/runtime/delegation.py), which runs the target's whole
        turn on the normal runtime path -- its own tools and policy,
        seeded evidence, tool calls executed by this same service, the
        answer-quality gate, its own budget -- and returns its
        AgentContinuationResult.

        DELEGATE is unreachable in production today
        (AgentPolicyGuard.check_delegation() always denies:
        allow_delegation defaults False and the access policy has no word
        for it). Not wrapped in a replay-safe @task as a whole: the
        target's tool calls are, individually, via _execute_tool(), but
        its reasoning calls re-run if the node replays after an
        approval. Revisit alongside adding real allow_delegation
        support.
        """

        target_agent_id = action.target_agent_id

        if not target_agent_id:
            raise ValueError(
                "Agent delegation requires a target_agent_id.",
            )

        budget = handle.lifecycle.begin_agent_hop()

        if not budget.allowed:
            return None

        request = handle.request

        message = AgentMessageSchema(
            sender=action.agent_id,
            recipient=target_agent_id,
            capability=AgentDecisionType.DELEGATE.value,
            payload={
                "request": request,
                "parameters": action.parameters,
            },
        )

        return await self._collaboration_bus.send(
            message=message,
        )

    @staticmethod
    def _request_question(request: object) -> str:
        """
        Extract the current user question from the real AgentRequestDTO contract.

        AgentRequestDTO does not expose a top-level ``question`` attribute.
        The current question is represented by the latest USER message in the
        request conversation. If no USER message exists, fall back to the
        request instruction rather than inventing a separate DTO field.
        """

        conversation = getattr(request, "conversation", None)
        messages = getattr(conversation, "messages", ()) if conversation else ()

        for message in reversed(messages):
            role = getattr(message, "role", None)
            if (
                role is MessageRoleEnum.USER
                or getattr(role, "value", None) == MessageRoleEnum.USER.value
            ):
                return getattr(message, "content", "") or ""

        return getattr(request, "instruction", "") or ""

    async def _gate_final(
        self,
        *,
        handle: AgentExecutionHandle,
        result: AgentExecutionResult,
    ) -> tuple[AgentExecutionResult | None, AnswerEvaluationSummary | None]:
        """
        Evaluate a proposed FINAL answer against accumulated evidence.

        Returns one of:

        - (None, summary with verified=True): accept the FINAL result
          as-is.
        - (a new result, None): insufficient, and a retry produced a
          new result to continue on.
        - (a terminal result, summary with verified=False): insufficient
          and nothing left to improve it -- the step budget is
          exhausted, or the retry ended the execution before a new
          decision was handled -- or the execution had already ended
          when this FINAL arrived, so it was never accepted. The answer is replaced with
          UNVERIFIED_ANSWER_MESSAGE and the execution ends with
          QUALITY_GATE_EXHAUSTED (S5). The caller must return this
          result, not gate it again: its decision is still the rejected
          FINAL, so re-gating it would loop.

        A groundedness or relevance failure specifically triggers a
        structural corrective-retrieval retry (_force_corrective_retrieval):
        a real TOOL_CALL to "retriever" is forced before the next FINAL
        attempt, rather than just re-asking the same LLM with a note and
        no new information. Those are the only two dimensions where more
        evidence is actually the right remedy (an ungrounded or
        off-topic answer needs new material, not just a nudge); a
        correctness or citation failure (the only other ways
        is_sufficient can return False) falls back to the weak
        re-ask-with-feedback retry below, since forcing a retrieval
        wouldn't address either.
        """

        decision = result.decision
        answer = decision.final_response if decision is not None else None

        if decision is None or not answer:
            return None, None

        if handle.lifecycle.state.status is not AgentExecutionStatus.RUNNING:
            # The runtime ended the execution (a budget ran out) after the
            # model proposed this FINAL but before accepting it, so its
            # text never became the response. It can't be accepted or
            # retried; the handle is closed.
            return self._reject_unverified(
                handle=handle,
                evaluation=None,
            )

        evidence = tuple(item.content for item in self._evidence_items(handle))
        general_knowledge = (
            not evidence
            and handle.evidence_coverage == "miss"
            and self._general_knowledge_allowed(handle)
        )

        completeness: AnswerCompletenessEnum | None = None
        if evidence or general_knowledge or not self._answer_quality_policy.require_evidence:
            # Not with no evidence where it is required: that answer is
            # replaced whatever it says.
            whole, completeness = await self._rewrite_if_cut_off(handle=handle, answer=answer)
            if whole != answer:
                answer = whole
                decision.final_response = whole
                handle.lifecycle.set_partial_response(whole)

        self._publish_draft_unless_rejected(
            answer=answer,
            evidence=evidence,
            general_knowledge=general_knowledge,
            drafting=_is_drafting(handle),
        )

        if general_knowledge:
            # The library was searched and has nothing on this question:
            # a corrective retrieval would find nothing again. Gate the
            # answer as general knowledge (label, no invented citations,
            # relevance) instead of replacing it with the no-sources reply.
            return await self._gate_general_knowledge_final(
                handle=handle,
                decision=decision,
                answer=answer,
                completeness=completeness,
            )

        if not self._has_library(handle):
            # RAG_ENABLED=false: the evidence-scoring checks (embedding
            # similarity, groundedness, corrective retrieval) are skipped
            # by design -- there is no library or embedding model. With no
            # evidence at all and evidence required (an upload withheld,
            # general knowledge not allowed), the no-sources reply still
            # applies. An answer built from tool or upload evidence is
            # accepted as such.
            if not evidence and self._answer_quality_policy.require_evidence:
                return self._reject_no_sources(handle=handle)
            return None, AnswerEvaluationSummary(
                groundedness=None,
                relevance=None,
                answer_basis=AnswerBasisEnum.TOOL_EVIDENCE,
                completeness=completeness,
            )

        evaluation = await self._evaluate(handle=handle, answer=answer, evidence=evidence)

        if evaluation.relevance_unavailable is True:
            # The embedding model is down, so relevance (and the other
            # embedding checks) couldn't be scored. Never accept an
            # unscored answer, and don't retry: a re-asked answer couldn't
            # be scored either (review G2, as for the judge below).
            logger.warning(
                "Answer not accepted: it could not be scored (embedding similarity unavailable).",
                extra={
                    "operation": "gate_final",
                    "reason": "similarity_unavailable",
                },
            )
            metrics.record_answer_retry_skipped(reason="similarity_unavailable")
            return self._reject_unverified(
                handle=handle,
                evaluation=evaluation,
            )

        if self._answer_quality_policy.is_sufficient(evaluation):
            return None, AnswerEvaluationSummary(
                # Half an answer can be fully grounded: the score would
                # vouch for what is missing.
                groundedness=(
                    None
                    if completeness is AnswerCompletenessEnum.INCOMPLETE
                    else evaluation.groundedness
                ),
                relevance=evaluation.relevance,
                completeness=completeness,
            )

        if evaluation.groundedness_detail.judge_unavailable:
            # The groundedness judge's provider is down: a corrective
            # retrieval and re-ask would cost more calls for an answer
            # the same judge couldn't check either (review R17).
            logger.warning(
                "Answer not retried: the groundedness judge provider is unavailable.",
                extra={
                    "operation": "gate_final",
                    "reason": "judge_provider_unavailable",
                },
            )
            metrics.record_answer_retry_skipped(reason="judge_provider_unavailable")
            return self._reject_unverified(
                handle=handle,
                evaluation=evaluation,
            )

        step_budget = handle.lifecycle.begin_step()
        if not step_budget.allowed:
            return self._reject_unverified(
                handle=handle,
                evaluation=evaluation,
            )

        rejected_response = handle.lifecycle.state.partial_response

        missing_evidence = (
            self._answer_quality_policy.require_evidence
            and not evaluation.groundedness_detail.applicable
        )

        if missing_evidence:
            # A1: one corrective retrieval. If it can't run or finds
            # nothing, no answer can be grounded -- don't re-ask the
            # model to answer from its own knowledge.
            retried = await self._force_corrective_retrieval(
                handle=handle,
                evaluation=evaluation,
            )

            if retried is None:
                return self._reject_unverified(
                    handle=handle,
                    evaluation=evaluation,
                )

            next_result = retried
        else:
            next_result = await self._retry_insufficient(
                handle=handle,
                evaluation=evaluation,
            )

        if (
            handle.lifecycle.state.status is not AgentExecutionStatus.RUNNING
            and handle.lifecycle.state.partial_response == rejected_response
        ):
            # The retry ended the execution (a budget ran out, or the
            # reasoning call failed) before any new decision was handled:
            # the response is still the answer just rejected.
            return self._reject_unverified(
                handle=handle,
                evaluation=evaluation,
            )

        return next_result, None

    async def _evaluate(
        self,
        *,
        handle: AgentExecutionHandle,
        answer: str,
        evidence: tuple[str, ...],
    ) -> AnswerEvaluationResult:
        """
        The answer's scores. Saved: if a resume judged an answer again that was
        rejected before the pause, and it passed, or the judge was down, the step
        would end there and never reach the message the user approved (MCP-15).
        """

        async def judge() -> AnswerEvaluationResult:
            return await self._answer_evaluator.evaluate(
                question=self._request_question(handle.request),
                answer=answer,
                evidence=evidence,
            )

        def load(scores: dict[str, Any]) -> AnswerEvaluationResult:
            detail = GroundednessResult(**scores["groundedness_detail"])
            return AnswerEvaluationResult(**{**scores, "groundedness_detail": detail})

        return await saved_since_2(_JUDGE_STEP, handle.saved_steps, judge, dump=asdict, load=load)

    async def _rewrite_if_cut_off(
        self,
        *,
        handle: AgentExecutionHandle,
        answer: str,
    ) -> tuple[str, AnswerCompletenessEnum | None]:
        """
        ``answer``, or when it looks cut off its one rewrite as plain text,
        and what to say about it if that one does too (or couldn't be
        written). Before anything is published or judged: the caller's checks
        all run on the text returned.
        """

        signal = self._cut_off_signal(handle=handle, answer=answer)
        if signal is None:
            return answer, None

        first = handle.completion
        rewritten = await handle.rewrite_answer(
            question=self._request_question(handle.request),
            style=self._answer_style(handle),
            reference=self._evidence_items(handle),
            unfinished=UnfinishedAnswer(
                text=answer,
                too_long=signal is CutOffSignal.OUTPUT_CAP,
                task=render_step_task(
                    instruction=handle.request.instruction,
                    arguments=handle.request.arguments,
                ),
            ),
        )
        if rewritten is not None:
            again = self._cut_off_signal(handle=handle, answer=rewritten)
            if again is None:
                return rewritten, None
            # Both cut off: the one that may only be short, else the longer.
            if (again is CutOffSignal.SHORT_LIST, len(rewritten)) >= (
                signal is CutOffSignal.SHORT_LIST,
                len(answer),
            ):
                answer, signal = rewritten, again
            else:
                handle.completion = first

        if signal is CutOffSignal.SHORT_LIST:
            return answer, AnswerCompletenessEnum.LIST_MAY_BE_SHORT
        return answer, AnswerCompletenessEnum.INCOMPLETE

    def _cut_off_signal(self, *, handle: AgentExecutionHandle, answer: str) -> CutOffSignal | None:
        """evaluation/cut_off.py's verdict, logged and kept with the signal only."""

        completion = handle.completion
        signal = find_cut_off(answer, finish_reason=completion.finish_reason)
        if signal is None and not _is_drafting(handle):
            signal = find_short_list(
                answer=answer,
                question=self._request_question(handle.request),
                evidence=[item.content for item in self._evidence_items(handle)],
            )
        if signal is None:
            return None
        handle.cut_off_signals.append(signal.value)
        logger.warning(
            "An answer looks cut off.",
            extra={
                "operation": "answer_cut_off",
                "execution_id": handle.request.context.execution_id,
                "agent_id": handle.agent_id,
                "signal": signal.value,
                "provider": completion.provider,
                "model": completion.model,
                "finish_reason": completion.finish_reason,
                "rewritten": handle.answer_rewritten,
            },
        )
        return signal

    def _answer_style(self, handle: AgentExecutionHandle) -> AnswerStyle:
        if _is_drafting(handle):
            return "drafting"
        return "evidence" if self._evidence_items(handle) else "general_knowledge"

    def _publish_draft_unless_rejected(
        self,
        *,
        answer: str,
        evidence: tuple[str, ...],
        general_knowledge: bool,
        drafting: bool = False,
    ) -> None:
        """
        chat.provisional_stream: publish the FINAL before it is gated, in the
        form the gate would accept (a general-knowledge answer without any
        label the model wrote). A draft the deterministic checks below are certain to
        replace is not published, so it never needs a correction: a
        general-knowledge answer that cites a source (_cites_sources; for a
        drafted document, also one naming a statute the list doesn't
        support), and, with RAG off, an answer with no evidence when
        evidence is required.
        """

        if general_knowledge:
            body = _strip_label(answer)
            if not body.strip() or _cites_sources(body, drafting=drafting):
                return
            if drafting and check_statutes(body) is not None:
                return
            publish_draft(body, evidence=evidence)
            return

        if (
            not self._library_available_fn()
            and not evidence
            and self._answer_quality_policy.require_evidence
        ):
            return

        publish_draft(answer, evidence=evidence)

    def _reject_unverified(
        self,
        *,
        handle: AgentExecutionHandle,
        evaluation: AnswerEvaluationResult | None,
    ) -> tuple[AgentExecutionResult, AnswerEvaluationSummary]:
        """
        End the execution with a fixed message in place of a FINAL
        answer that failed the quality gate: NO_SOURCES_ANSWER_MESSAGE
        (NO_EVIDENCE) when there is no evidence at all (A1), otherwise
        UNVERIFIED_ANSWER_MESSAGE (QUALITY_GATE_EXHAUSTED, S5).
        evaluation is None when the answer was never evaluated.
        """

        if self._evidence_items(handle):
            reason = TerminationReason.QUALITY_GATE_EXHAUSTED
            message = UNVERIFIED_ANSWER_MESSAGE
        else:
            reason = TerminationReason.NO_EVIDENCE
            message = NO_SOURCES_ANSWER_MESSAGE

        handle.lifecycle.partial(reason)
        handle.lifecycle.set_partial_response(message)

        return handle.terminal_result(), AnswerEvaluationSummary(
            groundedness=evaluation.groundedness if evaluation else None,
            relevance=evaluation.relevance if evaluation else None,
            verified=False,
        )

    async def _retry_insufficient(
        self,
        *,
        handle: AgentExecutionHandle,
        evaluation: AnswerEvaluationResult,
    ) -> AgentExecutionResult:
        """
        One retry after an insufficient FINAL: corrective retrieval when
        groundedness or relevance failed, otherwise (or when retrieval
        couldn't run) a re-ask with the evaluation as feedback.
        """

        groundedness_failed = (
            evaluation.groundedness_detail.applicable
            and evaluation.groundedness < self._answer_quality_policy.min_groundedness
        )
        relevance_failed = evaluation.relevance < self._answer_quality_policy.min_relevance

        if groundedness_failed or relevance_failed:
            retried = await self._force_corrective_retrieval(
                handle=handle,
                evaluation=evaluation,
            )

            if retried is not None:
                return retried

            # Corrective retrieval itself couldn't run (budget exhausted
            # or the tool call failed) -- fall through to the weak
            # retry below rather than giving up outright.

        handle.extend_reasoning_context(
            context=(
                RetrievedContentDTO(
                    source=RetrievalSourceEnum.MEMORY,
                    source_name="answer_evaluator",
                    content=(
                        f"Previous answer was insufficient "
                        f"(groundedness={evaluation.groundedness:.2f}, "
                        f"relevance={evaluation.relevance:.2f}, "
                        f"completeness={evaluation.completeness:.2f}). "
                        f"Provide additional evidence or a more complete answer."
                    ),
                    score=None,
                    metadata={"source_type": EVALUATION_FEEDBACK},
                ),
            ),
        )

        return await handle.reason()

    async def _force_corrective_retrieval(
        self,
        *,
        handle: AgentExecutionHandle,
        evaluation: AnswerEvaluationResult,
    ) -> AgentExecutionResult | None:
        """
        Force a real "retriever" TOOL_CALL before the next FINAL attempt.

        Deterministic, not another LLM guess: re-runs retrieval for the
        original question (broadened via a higher top_k) rather than
        asking the model to invent a "refined query" through another
        generation call -- structural correction, not more self-report.

        Returns the next reasoning result on success, or None if the
        retrieval itself couldn't be attempted/failed (budget exhausted,
        policy denial, tool error) or found no evidence -- callers fall
        back to the weak retry in that case, or, when evidence is
        required and there is none, to the "no sources" answer.
        Policy and budget checks: see _retrieve_evidence.
        """

        context = await self._retrieve_evidence(
            handle=handle,
            top_k=CORRECTIVE_RETRIEVAL_TOP_K,
        )

        if not context:
            # Retrieval couldn't run or found nothing new to ground an
            # answer in.
            return None

        if not self._record_reasoning_context(
            handle=handle,
            context=context,
        ):
            return handle.terminal_result()

        if not self._record_progress(
            handle=handle,
            context=context,
        ):
            return handle.terminal_result()

        handle.extend_reasoning_context(
            context=(
                RetrievedContentDTO(
                    source=RetrievalSourceEnum.MEMORY,
                    source_name="answer_evaluator",
                    content=(
                        f"Previous answer failed quality checks "
                        f"(groundedness={evaluation.groundedness:.2f}, "
                        f"relevance={evaluation.relevance:.2f}). Additional "
                        f"evidence was retrieved above for the same "
                        f"question -- use it to provide a better-grounded, "
                        f"more relevant answer, or state that the question "
                        f"cannot be answered from the available evidence."
                    ),
                    score=None,
                    metadata={"source_type": CORRECTIVE_RETRIEVAL_FEEDBACK},
                ),
            ),
        )

        return await handle.reason()

    @staticmethod
    def _search_found_nothing(tool_result: ToolResult) -> bool:
        if tool_result.tool_name not in _SEARCH_TOOLS:
            return False
        content = (tool_result.content or "").strip()
        return not content or content in NON_EVIDENCE_CONTENT

    def _has_library(self, handle: AgentExecutionHandle) -> bool:
        """As the turn found it when it started (seed_evidence)."""

        known = handle.library_available
        return self._library_available_fn() if known is None else known

    def library_miss(self, handle: AgentExecutionHandle) -> bool:
        """Whether seed_evidence found nothing that addresses the question."""

        return handle.evidence_coverage == "miss"

    def _general_knowledge_allowed(self, handle: AgentExecutionHandle) -> bool:
        """
        Whether a library miss may be answered from general knowledge.

        Not for a request with uploaded files: its answer has to come
        from the document (a withheld or unreadable upload is still not
        something general knowledge can answer about).
        """

        return self._answer_quality_policy.allow_general_knowledge and not (
            handle.request.context.uploaded_files
        )

    def _mark_library_miss(self, handle: AgentExecutionHandle) -> None:
        handle.evidence_coverage = "miss"
        if not self._general_knowledge_allowed(handle):
            return
        note = LIBRARY_MISS_NOTE if self._has_library(handle) else LIBRARY_DISABLED_NOTE
        if _is_drafting(handle):
            note = f"{note} {DRAFTING_NOTE}"
        handle.extend_reasoning_context(
            context=(runtime_feedback(note),),
        )

    def drafts_directly(self, handle: AgentExecutionHandle) -> bool:
        """
        Whether this step's document is drafted in one plain-text call
        (draft_document) instead of the decision loop.

        A drafting step (the plan's DRAFTING intent) with no uploads,
        where general knowledge is allowed. Not through the decision
        loop, because a whole document inside the JSON decision's
        final_response is unreliable: qwen/qwen3.8-27b on Groq closed the
        string after ~140 tokens, mid-sentence, with finish_reason "stop"
        (JA-125 eval, 2026-12-18), and models asked for the parties'
        details (NEED_INPUT) instead of leaving blanks. With uploads the
        document has to come from them, so the normal path applies.
        """

        return _is_drafting(handle) and self._general_knowledge_allowed(handle)

    async def draft_document(
        self,
        *,
        handle: AgentExecutionHandle,
    ) -> AgentContinuationResult:
        """
        Draft the requested document in one plain-text call and gate it
        with the draft-aware checks (answer_without_library with the
        DRAFTING prompt): no source marks, every statute named on the
        curated list, relevance. A statute rejection is redrafted once
        with the finding; rejected again, it is the fixed no-sources reply.

        The library is searched first (seed_evidence: policy-checked,
        budgeted, nothing when RAG is off): passages it records are given
        to the draft as reference material and become the answer's
        citations and sources. On a miss the draft is general knowledge.
        """

        await self.seed_evidence(handle=handle)
        return await self.answer_without_library(
            handle=handle,
            reference=self._evidence_items(handle),
        )

    async def answer_without_library(
        self,
        *,
        handle: AgentExecutionHandle,
        tool_results: tuple[ToolResult, ...] = (),
        reference: tuple[RetrievedContentDTO, ...] = (),
    ) -> AgentContinuationResult:
        """
        Answer once when the indexed library has nothing on the question.

        With AnswerQualityPolicy.allow_general_knowledge: one draft from
        the model's general knowledge, accepted only if it is relevant to
        the question and cites nothing (_gate_general_knowledge), and
        marked answer_basis GENERAL_KNOWLEDGE (no label in the text). Otherwise,
        or when that gate rejects it, the fixed NO_SOURCES_ANSWER_MESSAGE
        (NO_EVIDENCE). Never re-enters the tool loop.

        A drafted document (draft_document) may come with ``reference``,
        the library passages seed_evidence recorded: they go into the
        draft call, and an accepted draft is answer_basis LIBRARY. A draft
        rejected for a statute is redrafted once, told which statute and,
        when the Act is listed, its title and year (statutes.retry_reference);
        only a second rejection gives the no-sources reply.
        """

        if not self._general_knowledge_allowed(handle):
            return self._no_sources(handle=handle, tool_results=tool_results)

        question = self._request_question(handle.request)
        drafting = _is_drafting(handle)
        evidence = tuple(item.content for item in reference)
        correction: str | None = None
        outcome = _GateOutcome(summary=None)
        body = ""
        completeness: AnswerCompletenessEnum | None = None

        for attempt in (1, 2):
            draft = await handle.write_answer(
                question=question,
                style="drafting" if drafting else "general_knowledge",
                reference=reference,
                correction=correction,
            )

            if draft is None:
                # Budget, clock or provider failure: the lifecycle already
                # holds the reason and its sentence.
                return AgentContinuationResult(
                    result=handle.terminal_result(),
                    tool_results=tool_results,
                )

            draft, completeness = await self._rewrite_if_cut_off(handle=handle, answer=draft)
            body = _strip_label(draft)
            self._publish_draft_unless_rejected(
                answer=draft, evidence=evidence, general_knowledge=True, drafting=drafting
            )
            outcome = await self._gate_general_knowledge(
                question=question, body=body, drafting=drafting, attempt=attempt
            )

            if attempt == 2:
                logger.info(
                    "Redrafted document %s.",
                    "accepted" if outcome.summary is not None else "rejected again",
                    extra={
                        "operation": "draft_statute_retry",
                        "attempt": attempt,
                        "accepted": outcome.summary is not None,
                    },
                )
            problem = outcome.statute_problem
            if outcome.summary is not None or problem is None or attempt == 2:
                break
            # A statute the list doesn't support: draft once more, told
            # which one (and the listed title and year, if it is listed).
            correction = retry_reference(problem)
            logger.info(
                "Drafting the document once more: the statute check rejected one.",
                extra={
                    "operation": "draft_statute_retry",
                    "attempt": attempt,
                    "reason": problem.reason,
                    "statute": problem.statute,
                    "listed": list(problem.listed),
                },
            )

        if outcome.summary is None:
            return self._no_sources(handle=handle, tool_results=tool_results)

        summary = replace(outcome.summary, completeness=completeness)
        if reference:
            summary = replace(summary, answer_basis=AnswerBasisEnum.LIBRARY)

        result = handle.accept_final(
            answer=body,
            reason="indexed library has no evidence for this question",
        )
        return AgentContinuationResult(
            result=result,
            tool_results=tool_results,
            evaluation_summary=summary,
        )

    async def _gate_general_knowledge(
        self,
        *,
        question: str,
        body: str,
        drafting: bool = False,
        attempt: int = 1,
    ) -> _GateOutcome:
        """
        The verdict on a general-knowledge answer: its summary when
        accepted; for a draft rejected over a statute, that problem too
        (answer_without_library redrafts once). ``attempt`` is logged.

        Rejected when it cites anything (there is no library source to
        cite, so any citation is invented), when relevance can't be
        scored, or when it is below the policy's min_relevance. There
        is no evidence, so groundedness is not applicable. With
        RAG_ENABLED=false (library_available=False) relevance is not
        scored, by design (no embedding model); the citation check stays.

        A drafted document (``drafting``, the plan's DRAFTING intent) may
        number its own clauses, rules and paragraphs, so section/clause
        numbers are not read as citations; every other mark still is.
        Instead, each statute it names must be on the curated list
        (statutes.check_statutes): an unknown Act, a wrong year or a
        section outside a recorded range rejects it, logged with the
        statute named.
        """

        mark = _citation_mark(body, drafting=drafting) if body.strip() else ""
        if mark is not None:
            logger.warning(
                "General-knowledge answer rejected: empty or cites a source.",
                extra={
                    "operation": "gate_general_knowledge",
                    "reason": "citation",
                    "drafting": drafting,
                    "attempt": attempt,
                    "mark": mark[:40],
                },
            )
            return _GateOutcome(summary=None)

        if drafting:
            problem = check_statutes(body)
            if problem is not None:
                logger.warning(
                    "Drafted document rejected: it names a statute the list doesn't support.",
                    extra={
                        "operation": "gate_general_knowledge",
                        "reason": problem.reason,
                        "statute": problem.statute,
                        "detail": problem.detail,
                        "listed": list(problem.listed),
                        "drafting": True,
                        "attempt": attempt,
                    },
                )
                return _GateOutcome(summary=None, statute_problem=problem)

        if not self._library_available_fn():
            # RAG_ENABLED=false: no embedding model to score relevance
            # with, by design. The invented-citation check above still
            # applies.
            return _GateOutcome(
                summary=AnswerEvaluationSummary(
                    groundedness=None,
                    relevance=None,
                    answer_basis=AnswerBasisEnum.GENERAL_KNOWLEDGE,
                )
            )

        evaluation = await self._answer_evaluator.evaluate(
            question=question,
            answer=body,
            evidence=(),
        )

        if (
            evaluation.relevance_unavailable
            or evaluation.relevance < self._answer_quality_policy.min_relevance
        ):
            logger.warning(
                "General-knowledge answer rejected: not relevant enough.",
                extra={
                    "operation": "gate_general_knowledge",
                    "reason": "relevance",
                    "relevance": evaluation.relevance,
                    "relevance_unavailable": evaluation.relevance_unavailable,
                    "drafting": drafting,
                    "attempt": attempt,
                },
            )
            return _GateOutcome(summary=None)

        return _GateOutcome(
            summary=AnswerEvaluationSummary(
                groundedness=None,
                relevance=evaluation.relevance,
                verified=True,
                answer_basis=AnswerBasisEnum.GENERAL_KNOWLEDGE,
            )
        )

    async def _gate_general_knowledge_final(
        self,
        *,
        handle: AgentExecutionHandle,
        decision: AgentDecision | None,
        answer: str,
        completeness: AnswerCompletenessEnum | None,
    ) -> tuple[AgentExecutionResult | None, AnswerEvaluationSummary]:
        """_gate_final's branch for a FINAL on a library miss."""

        body = _strip_label(answer)
        summary = (
            await self._gate_general_knowledge(
                question=self._request_question(handle.request),
                body=body,
                drafting=_is_drafting(handle),
            )
        ).summary

        if summary is None:
            return self._reject_no_sources(handle=handle)

        if decision is not None:
            decision.final_response = body
        handle.lifecycle.set_partial_response(body)
        return None, replace(summary, completeness=completeness)

    @staticmethod
    def _reject_no_sources(
        *,
        handle: AgentExecutionHandle,
    ) -> tuple[AgentExecutionResult, AnswerEvaluationSummary]:
        handle.lifecycle.partial(TerminationReason.NO_EVIDENCE)
        handle.lifecycle.set_partial_response(NO_SOURCES_ANSWER_MESSAGE)
        return handle.terminal_result(), AnswerEvaluationSummary(
            groundedness=None,
            relevance=None,
            verified=False,
        )

    def _no_sources(
        self,
        *,
        handle: AgentExecutionHandle,
        tool_results: tuple[ToolResult, ...],
    ) -> AgentContinuationResult:
        result, summary = self._reject_no_sources(handle=handle)
        return AgentContinuationResult(
            result=result,
            tool_results=tool_results,
            evaluation_summary=summary,
        )

    async def seed_evidence(
        self,
        *,
        handle: AgentExecutionHandle,
    ) -> None:
        """
        Retrieve evidence for the latest user question into the
        handle's reasoning_context before its first reasoning call (A1),
        so the agent starts from sources instead of its own knowledge.

        Policy-checked and budgeted like any retriever call; does
        nothing when the agent may not use the retriever, the budget is
        spent, or nothing is found. Called by AgentExecutionNode.

        Also decides handle.evidence_coverage: "miss" when the retrieval
        ran and found nothing above rag_min_rerank_score, or when the
        coverage judge says the passages don't address the question
        (they are then not recorded as evidence); "covered" when the
        judge agrees they do; "unknown" when retrieval couldn't run or
        the judge couldn't decide (the normal grounded path follows).
        On a miss the agent still reasons (a greeting, a memory question
        or a tool request needs no library evidence), with a note that
        the library was searched and has nothing on the question; a FINAL
        then goes through _gate_final's general-knowledge branch instead
        of a corrective retrieval that would find nothing again.
        """

        async def library() -> bool:
            return self._library_available_fn()

        handle.library_available = await saved_since_2(_LIBRARY_STEP, handle.saved_steps, library)

        if not handle.library_available:
            # RAG_ENABLED=false: nothing to search, so the question is a
            # library miss before any tool call or budget is spent.
            self._mark_library_miss(handle)
            return

        publish_progress("searching")
        try:
            await self._seed_from_library(handle=handle)
        finally:
            publish_progress("drafting")

    async def _seed_from_library(
        self,
        *,
        handle: AgentExecutionHandle,
    ) -> None:
        """seed_evidence()'s retrieval and coverage decision (RAG on)."""

        context = await self._retrieve_evidence(
            handle=handle,
            top_k=SEED_RETRIEVAL_TOP_K,
        )

        if context is None:
            return

        if not context:
            self._mark_library_miss(handle)
            return

        covered: bool | None = None
        if (judge := self._evidence_coverage_judge) is not None:

            async def judge_coverage() -> bool | None:
                return await judge.covers(
                    question=self._request_question(handle.request),
                    passages=[item.content for item in context],
                )

            covered = await saved_since_2(_COVERAGE_STEP, handle.saved_steps, judge_coverage)

        if covered is False:
            self._mark_library_miss(handle)
            return

        handle.evidence_coverage = "covered" if covered else "unknown"
        self._record_reasoning_context(
            handle=handle,
            context=context,
        )

    async def _retrieve_evidence(
        self,
        *,
        handle: AgentExecutionHandle,
        top_k: int,
    ) -> tuple[RetrievedContentDTO, ...] | None:
        """
        One system-initiated "retriever" call for the latest user
        question, checked against the agent's policy and tool-call
        budget. Returns the evidence found (possibly empty), or None when
        the call couldn't run or failed.

        Goes through AgentPolicyGuard.check_tool() like any other tool
        call (agents/runtime/execution.py checks the same way for an
        LLM-proposed TOOL_CALL) -- this is a system-initiated call, not
        the LLM's, but it still uses a real tool and must respect the
        same policy the agent is bound by.
        """

        permission = self._agent_policy_guard.check_tool(
            policy=handle.policy,
            tool_name="retriever",
        )

        if not permission.allowed:
            return None

        tool_budget = handle.lifecycle.begin_tool_call()

        if not tool_budget.allowed:
            return None

        async def search() -> dict[str, Any] | None:
            try:
                with acting_agent(handle.agent_id):
                    result = await self._tool_execution_service.execute(
                        tool_name="retriever",
                        parameters={
                            "query": self._request_question(handle.request),
                            "top_k": top_k,
                        },
                    )
            except ToolNotFoundError:
                # No "retriever" tool registered for this deployment/agent.
                return None
            return result.to_dict()

        found = await saved_since_2(_SEARCH_STEP, handle.saved_steps, search)
        if found is None:
            return None
        tool_result = ToolResult.from_dict(found)

        if not tool_result.success:
            return None

        return tuple(
            item
            for item in ToolResultConverter.to_reasoning_context(result=tool_result)
            if item.content not in NON_EVIDENCE_CONTENT
        )

    @staticmethod
    def _evidence_items(
        handle: AgentExecutionHandle,
    ) -> tuple[RetrievedContentDTO, ...]:
        """
        The reasoning_context items an answer can be grounded in: all of
        them except the gate's own feedback notes and the retriever's
        "nothing found" results.
        """

        return tuple(
            item
            for item in handle.reasoning_context
            if not is_feedback(item) and item.content not in NON_EVIDENCE_CONTENT
        )

    @staticmethod
    def _record_progress(
        *,
        handle: AgentExecutionHandle,
        context: tuple[RetrievedContentDTO, ...],
    ) -> bool:
        """
        Record a deterministic progress identity for newly returned
        information.

        The continuation loop is already bounded by AgentLifecycle. This
        method only supplies the lifecycle with a stable identity for the
        information produced by the latest internal action.

        Equal information produces the same key, regardless of dictionary
        ordering or object representation. New information produces a new
        key and resets the consecutive no-progress counter.
        """

        payload = [
            {
                "content": item.content,
                "metadata": item.metadata or {},
                "score": item.score,
                "source": item.source.value if hasattr(item.source, "value") else str(item.source),
                "source_name": item.source_name,
            }
            for item in context
        ]

        serialized = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )

        progress_key = hashlib.sha256(
            serialized.encode("utf-8"),
        ).hexdigest()

        result = handle.lifecycle.record_progress(
            progress_key,
        )

        return result.allowed

    @staticmethod
    def _record_reasoning_context(
        *,
        handle: AgentExecutionHandle,
        context: tuple[RetrievedContentDTO, ...],
    ) -> bool:
        """
        Record converted evidence/context within lifecycle budgets.
        """

        if not context:
            return True

        count = len(context)
        state = handle.lifecycle.state
        budget = state.budget

        if state.evidence_count + count > budget.max_evidence_items:
            handle.lifecycle.partial(
                TerminationReason.PARTIAL_MAX_EVIDENCE_ITEMS,
            )
            return False

        if state.context_count + count > budget.max_context_items:
            handle.lifecycle.partial(
                TerminationReason.PARTIAL_MAX_CONTEXT_ITEMS,
            )
            return False

        evidence_budget = handle.lifecycle.record_evidence(
            count=count,
        )

        if not evidence_budget.allowed:
            return False

        context_budget = handle.lifecycle.record_context(
            count=count,
        )

        if not context_budget.allowed:
            return False

        handle.extend_reasoning_context(
            context=context,
        )

        return True

    @staticmethod
    def _delegation_to_reasoning_context(
        *,
        action: AgentActionRequestDTO,
        result: object,
    ) -> tuple[RetrievedContentDTO, ...]:
        """
        Convert delegated-agent output into reasoning context.

        A DelegatedAgentRunner returns the target's whole turn
        (AgentContinuationResult): its tool calls have already run and
        its answer has been through the answer-quality gate. Only a
        completed, verified FINAL answer becomes context the delegating
        agent can build on; anything else (a budget-exhausted, failed or
        unverified turn) becomes a runtime note saying so, never
        evidence. The decision object itself is never stringified into
        the prompt.

        Delegated-agent output is not retrieval evidence, so it is
        represented using the existing MEMORY retrieval source.
        """

        if result is None:
            return ()

        target = action.target_agent_id or "delegated_agent"

        if isinstance(result, AgentContinuationResult):
            content = _verified_delegated_answer(result)

            if content is None:
                reason = result.result.termination_reason or result.result.status.value
                return (
                    runtime_feedback(
                        f"Agent '{target}' could not produce a verified answer "
                        f"({reason}). Answer from the evidence you have.",
                    ),
                )

        elif isinstance(result, str):
            content = result
        else:
            content = str(result)

        if not content:
            return ()

        return (
            RetrievedContentDTO(
                source=RetrievalSourceEnum.MEMORY,
                source_name=target,
                content=content,
                score=None,
                metadata={
                    "source_type": "agent_delegation",
                    "target_agent_id": action.target_agent_id,
                },
            ),
        )


def _verified_delegated_answer(result: AgentContinuationResult) -> str | None:
    """A delegated turn's answer, if it completed with a verified FINAL."""

    turn = result.result
    decision = turn.decision

    if (
        turn.status is not ExecutionStatusEnum.COMPLETED
        or decision is None
        or decision.decision_type is not AgentDecisionType.FINAL
        or not decision.final_response
        or (result.evaluation_summary is not None and not result.evaluation_summary.verified)
    ):
        return None

    return decision.final_response
