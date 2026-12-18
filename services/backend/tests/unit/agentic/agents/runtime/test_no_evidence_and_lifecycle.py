"""
No-evidence handling, general-knowledge answers, terminal lifecycle states
and provider-failure messages, on the real execution/lifecycle/continuation
stack. Only the LLM client, the tool execution boundary, the answer
evaluator and the coverage judge are controlled.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.agents.legal import LegalAgent
from agentic.agents.runtime.continuation import (
    GENERAL_KNOWLEDGE_LABEL,
    NO_SOURCES_ANSWER_MESSAGE,
    AgentContinuationService,
)
from agentic.agents.runtime.execution import AgentExecution, llm_failure_message
from agentic.agents.runtime.lifecycle.budget import AgentExecutionBudget
from agentic.agents.runtime.lifecycle.termination import (
    OUTPUT_TRUNCATED_MESSAGE,
    PROVIDER_LIMIT_MESSAGE,
    PROVIDER_RATE_LIMITED_MESSAGE,
    PROVIDER_TIMEOUT_MESSAGE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    TERMINATION_MESSAGES,
    AgentExecutionStatus,
    TerminationReason,
)
from agentic.agents.runtime.retry import RetryClassifier
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision, AgentToolCall
from agentic.decisions.validator import AgentDecisionValidator
from agentic.evaluation.answer import (
    AnswerEvaluationResult,
    AnswerQualityPolicy,
    GroundednessResult,
)
from agentic.evaluation.evidence_coverage import EvidenceCoverageJudge
from agentic.execution.config import ExecutionRetryPolicy
from agentic.policy.agent_policy import StaticAgentPolicyProvider
from agentic.policy.guard import AgentPolicyGuard
from agentic.policy.schemas import AgentPolicy
from agentic.policy.tool_permission import ToolPermissionGuard
from agentic.registry.agent import AgentRegistry
from agentic.registry.tool import ToolRegistry
from agentic.tools.result import ToolEvidence, ToolResult
from agentic.tools.retrieval import NO_RESULTS_CONTENT
from core.dto.agent import AgentContextDTO, AgentRequestDTO
from core.dto.clients.llm import LLMResponseDTO, LLMTokenUsageDTO
from core.dto.conversation import ConversationDTO
from core.dto.message import MessageDTO
from core.enums import AnswerBasisEnum, MessageRoleEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientConnectionError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
)
from core.stream_events import DraftAnswer, Progress, stream_event_scope

AGENT_ID = "legal"
QUESTION = "what is article 21 in india?"
HANDLOOM_CHUNK = (
    "3. Power to specify articles for exclusive production by handlooms.--(1) "
    "The Central Government may reserve any article or class of articles..."
)
GK_BODY = (
    "Article 21 of the Constitution of India protects the right to life and "
    "personal liberty: no person shall be deprived of them except according "
    "to procedure established by law."
)


def _request() -> AgentRequestDTO:
    return AgentRequestDTO(
        conversation=ConversationDTO(
            messages=(MessageDTO(role=MessageRoleEnum.USER, content=QUESTION),),
        ),
        instruction="Answer the user's legal question.",
        arguments={},
        context=AgentContextDTO(
            user_id="test-user",
            execution_id="test-execution",
            thread_id="test-thread",
            message_id="test-event",
        ),
    )


def _search_result(content: str) -> ToolResult:
    return ToolResult(
        tool_name="retriever",
        success=True,
        content=content,
        evidence=(ToolEvidence(content=content, score=0.9, source="rag"),),
        error=None,
    )


def _tool_call(query: str) -> AgentDecision:
    return AgentDecision(
        decision_type=AgentDecisionType.TOOL_CALL,
        tool_call=AgentToolCall(tool_name="retriever", parameters={"query": query}),
    )


def _evaluation(*, relevance: float, unavailable: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        groundedness=0.0,
        relevance=relevance,
        completeness=0.5,
        relevance_unavailable=unavailable,
        groundedness_detail=SimpleNamespace(applicable=False, judge_unavailable=False),
    )


def _grounded() -> AnswerEvaluationResult:
    return AnswerEvaluationResult(
        groundedness=0.9,
        relevance=0.9,
        completeness=0.9,
        correctness=None,
        citation_precision=1.0,
        citation_coverage=1.0,
        groundedness_detail=GroundednessResult(score=0.9, applicable=True),
    )


@pytest.fixture
def llm_client() -> AsyncMock:
    client = AsyncMock()
    client.model = "openai/gpt-oss-120b"
    client.generate_structured = AsyncMock()
    client.generate = AsyncMock()
    return client


@pytest.fixture
def execution(llm_client: AsyncMock) -> AgentExecution:
    registry = AgentRegistry()
    registry.register(component=LegalAgent(llm_client=llm_client))
    policy = AgentPolicy(agent_id=AGENT_ID, allowed_tools=frozenset({"retriever"}))
    return AgentExecution(
        agent_registry=registry,
        retry_policy=ExecutionRetryPolicy(max_attempts=1),
        retry_classifier=RetryClassifier(),
        decision_validator=AgentDecisionValidator(),
        agent_policy_provider=StaticAgentPolicyProvider(policies={AGENT_ID: policy}),
        agent_policy_guard=AgentPolicyGuard(tool_permission_guard=ToolPermissionGuard()),
        tool_registry=ToolRegistry(),
        agent_budget=AgentExecutionBudget(),
    )


def _continuation(
    *,
    tool_results: list[ToolResult],
    evaluation: SimpleNamespace,
    allow_general_knowledge: bool = True,
    judge: EvidenceCoverageJudge | None = None,
) -> AgentContinuationService:
    tools = MagicMock()
    tools.execute = AsyncMock(side_effect=tool_results)
    evaluator = AsyncMock()
    evaluator.evaluate.return_value = evaluation
    return AgentContinuationService(
        tool_execution_service=tools,
        collaboration_bus=MagicMock(),
        answer_evaluator=evaluator,
        answer_quality_policy=AnswerQualityPolicy(
            require_evidence=True,
            allow_general_knowledge=allow_general_knowledge,
        ),
        agent_policy_guard=AgentPolicyGuard(tool_permission_guard=ToolPermissionGuard()),
        compliance_log=AsyncMock(),
        no_evidence_tool_steps=2,
        evidence_coverage_judge=judge,
    )


def _gk_reply(text: str) -> LLMResponseDTO:
    return LLMResponseDTO(
        content=text,
        provider="groq",
        model="openai/gpt-oss-120b",
        usage=LLMTokenUsageDTO(prompt_tokens=10, completion_tokens=10, total_tokens=20),
    )


# ----------------------------------------------------------------------
# Off-corpus question: coverage judge, direct general-knowledge answer
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_label_the_model_writes_is_stripped_from_a_general_knowledge_answer(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    """The old label sentence, if the model still writes it, never reaches the answer."""

    judge = EvidenceCoverageJudge(
        judge=AsyncMock(return_value='{"covered": false, "reason": "handloom articles"}')
    )
    continuation = _continuation(
        tool_results=[_search_result(HANDLOOM_CHUNK)],
        evaluation=_evaluation(relevance=0.82),
        judge=judge,
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=f"{GENERAL_KNOWLEDGE_LABEL}\n\n{GK_BODY}",
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    result = await continuation.execute(handle=handle, initial_result=await handle.reason())

    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert handle.lifecycle.state.partial_response == GK_BODY
    assert result.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE


@pytest.mark.asyncio
async def test_a_judged_miss_answers_from_general_knowledge_marked_by_answer_basis(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    """
    The seed found only the Handlooms Act's "articles"; the coverage judge
    says that doesn't address the question. The agent still reasons (with
    a note, not evidence), answers FINAL, and _gate_final gates it as
    general knowledge: relevant, no corrective retrieval, answer_basis
    GENERAL_KNOWLEDGE and no label in the text.
    """

    judge = EvidenceCoverageJudge(
        judge=AsyncMock(return_value='{"covered": false, "reason": "handloom articles"}')
    )
    continuation = _continuation(
        tool_results=[_search_result(HANDLOOM_CHUNK)],
        evaluation=_evaluation(relevance=0.82),
        judge=judge,
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=GK_BODY,
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)

    assert handle.evidence_coverage == "miss"
    # The handloom chunk is not evidence: only the runtime's note is added.
    assert [item.source_name for item in handle.reasoning_context] == ["runtime_feedback"]
    assert continuation._evidence_items(handle) == ()

    initial = await handle.reason()
    result = await continuation.execute(handle=handle, initial_result=initial)

    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    # The text carries no label: answer_basis marks it, clients show one.
    answer = handle.lifecycle.state.partial_response
    assert answer == GK_BODY
    assert "general information" not in answer
    assert result.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE
    assert result.evaluation_summary.groundedness is None
    # One reasoning call, no corrective retrieval (only the seed searched).
    assert llm_client.generate_structured.await_count == 1
    assert continuation._tool_execution_service.execute.await_count == 1


@pytest.mark.asyncio
async def test_the_draft_published_for_a_provisional_stream_is_the_labeled_answer(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    """
    chat.provisional_stream: _gate_final publishes the FINAL before gating
    it, already in the form the gate would accept (with the
    general-knowledge label), plus progress around the seed retrieval.
    """

    judge = EvidenceCoverageJudge(
        judge=AsyncMock(return_value='{"covered": false, "reason": "handloom articles"}')
    )
    continuation = _continuation(
        tool_results=[_search_result(HANDLOOM_CHUNK)],
        evaluation=_evaluation(relevance=0.82),
        judge=judge,
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=GK_BODY,
    )

    with stream_event_scope() as sink:
        handle = await execution.start(agent_id=AGENT_ID, request=_request())
        await continuation.seed_evidence(handle=handle)
        initial = await handle.reason()
        await continuation.execute(handle=handle, initial_result=initial)
        events = sink.drain()

    assert events[:2] == [Progress(phase="searching"), Progress(phase="drafting")]
    drafts = [event for event in events if isinstance(event, DraftAnswer)]
    assert drafts == [DraftAnswer(text=handle.lifecycle.state.partial_response, evidence=())]


@pytest.mark.asyncio
async def test_a_miss_final_that_cites_a_source_gets_the_no_sources_reply(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    continuation = _continuation(
        tool_results=[_search_result(NO_RESULTS_CONTENT)],
        evaluation=_evaluation(relevance=0.9),
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=f"{GK_BODY} (Constitution of India, p. 12) [1]",
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    initial = await handle.reason()
    result = await continuation.execute(handle=handle, initial_result=initial)

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
async def test_a_draft_the_citation_check_will_replace_is_not_published(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    """
    chat.provisional_stream: a general-knowledge FINAL that cites a source
    is certain to be replaced (no-sources reply), so no draft is sent and
    no correction is needed.
    """

    continuation = _continuation(
        tool_results=[_search_result(NO_RESULTS_CONTENT)],
        evaluation=_evaluation(relevance=0.9),
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=f"{GK_BODY} (Constitution of India, p. 12) [1]",
    )

    with stream_event_scope() as sink:
        handle = await execution.start(agent_id=AGENT_ID, request=_request())
        await continuation.seed_evidence(handle=handle)
        initial = await handle.reason()
        await continuation.execute(handle=handle, initial_result=initial)
        events = sink.drain()

    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE
    assert not [event for event in events if isinstance(event, DraftAnswer)]


@pytest.mark.asyncio
async def test_a_general_knowledge_answer_that_cites_a_source_is_replaced(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    continuation = _continuation(
        tool_results=[_search_result(NO_RESULTS_CONTENT)],
        evaluation=_evaluation(relevance=0.9),
    )
    llm_client.generate.return_value = _gk_reply(f"{GK_BODY} [1] Sources: Constitution, p. 12")

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    assert handle.evidence_coverage == "miss"

    result = await continuation.answer_without_library(handle=handle)

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE
    assert result.evaluation_summary.verified is False


@pytest.mark.asyncio
async def test_an_irrelevant_general_knowledge_answer_is_replaced(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    continuation = _continuation(
        tool_results=[_search_result(NO_RESULTS_CONTENT)],
        evaluation=_evaluation(relevance=0.2),
    )
    llm_client.generate.return_value = _gk_reply("Handlooms are wooden frames.")

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    result = await continuation.answer_without_library(handle=handle)

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
async def test_with_general_knowledge_off_a_miss_gets_the_library_only_reply_without_a_call(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    continuation = _continuation(
        tool_results=[_search_result(NO_RESULTS_CONTENT)],
        evaluation=_evaluation(relevance=0.9),
        allow_general_knowledge=False,
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    result = await continuation.answer_without_library(handle=handle)

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE
    llm_client.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_covered_verdict_keeps_the_evidence_and_the_grounded_path(
    execution: AgentExecution,
) -> None:
    judge = EvidenceCoverageJudge(judge=AsyncMock(return_value='{"covered": true}'))
    continuation = _continuation(
        tool_results=[_search_result("Section 43: penalty for damage to computer system.")],
        evaluation=_evaluation(relevance=0.9),
        judge=judge,
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)

    assert handle.evidence_coverage == "covered"
    assert len(handle.reasoning_context) == 1


@pytest.mark.asyncio
async def test_an_unavailable_judge_fails_open_to_the_grounded_path(
    execution: AgentExecution,
) -> None:
    judge = EvidenceCoverageJudge(judge=AsyncMock(side_effect=ClientRateLimitError()))
    continuation = _continuation(
        tool_results=[_search_result(HANDLOOM_CHUNK)],
        evaluation=_evaluation(relevance=0.9),
        judge=judge,
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)

    assert handle.evidence_coverage == "unknown"
    assert len(handle.reasoning_context) == 1


# ----------------------------------------------------------------------
# No-evidence exit from the tool loop
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_empty_searches_stop_the_loop_and_answer(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    """
    The seed found evidence (so the loop runs), but the model keeps
    searching and finds nothing twice: the runtime stops searching and
    answers once, instead of calling tools until the clock runs out.
    """

    continuation = _continuation(
        tool_results=[
            _search_result("Section 1: short title and extent."),  # seed
            _search_result(NO_RESULTS_CONTENT),
            _search_result(NO_RESULTS_CONTENT),
        ],
        evaluation=_evaluation(relevance=0.8),
    )
    # Would search forever if the runtime let it.
    llm_client.generate_structured.side_effect = [
        _tool_call("article 21"),
        _tool_call("right to life"),
        _tool_call("constitution article 21"),
    ]
    llm_client.generate.return_value = _gk_reply(GK_BODY)

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    initial = await handle.reason()

    result = await asyncio.wait_for(
        continuation.execute(handle=handle, initial_result=initial),
        timeout=5,
    )

    assert llm_client.generate_structured.await_count == 2
    assert result.result.decision.final_response == GK_BODY
    assert result.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE
    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert len(result.tool_results) == 2


@pytest.mark.asyncio
async def test_a_search_that_finds_something_resets_the_empty_count(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    continuation = _continuation(
        tool_results=[
            _search_result("seed evidence"),
            _search_result(NO_RESULTS_CONTENT),
            _search_result("Section 43 penalty text"),
            _search_result(NO_RESULTS_CONTENT),
        ],
        evaluation=_evaluation(relevance=0.8),
    )
    llm_client.generate_structured.side_effect = [
        _tool_call("a"),
        _tool_call("b"),
        _tool_call("c"),
        AgentDecision(decision_type=AgentDecisionType.FINAL, final_response="done"),
    ]
    continuation._answer_evaluator.evaluate.return_value = _grounded()

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    initial = await handle.reason()
    result = await asyncio.wait_for(
        continuation.execute(handle=handle, initial_result=initial),
        timeout=5,
    )

    # No exit after the first empty search: the second search found text.
    assert llm_client.generate.await_count == 0
    assert result.result.decision.final_response == "done"
    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED


# ----------------------------------------------------------------------
# Lifecycle terminal states
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_accepted_final_ends_completed_not_running(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    continuation = _continuation(
        tool_results=[_search_result("Section 43 penalty text")],
        evaluation=_grounded(),
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response="Section 43 imposes a penalty.",
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    initial = await handle.reason()
    result = await continuation.execute(handle=handle, initial_result=initial)

    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert handle.lifecycle.state.termination_reason is TerminationReason.COMPLETED
    assert result.evaluation_summary.verified is True
    assert result.evaluation_summary.answer_basis == "library"


@pytest.mark.asyncio
async def test_a_provider_failure_ends_failed_with_a_specific_message(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    llm_client.generate_structured.side_effect = ClientServiceUnavailableError()

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    result = await handle.reason()

    assert handle.lifecycle.state.status is AgentExecutionStatus.FAILED
    assert result.termination_reason == TerminationReason.FAILED_LLM.value
    assert handle.lifecycle.state.partial_response == PROVIDER_UNAVAILABLE_MESSAGE


@pytest.mark.asyncio
async def test_a_cancelled_reasoning_call_ends_cancelled_not_running(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    started = asyncio.Event()

    async def hang(**_: object) -> AgentDecision:
        started.set()
        await asyncio.sleep(60)
        raise AssertionError("not reached")

    llm_client.generate_structured.side_effect = hang

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    task = asyncio.create_task(handle.reason())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert handle.lifecycle.state.status is AgentExecutionStatus.CANCELLED
    assert handle.lifecycle.state.termination_reason is TerminationReason.CANCELLED


@pytest.mark.asyncio
async def test_terminal_states_are_idempotent_and_mutually_exclusive(
    execution: AgentExecution,
) -> None:
    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    lifecycle = handle.lifecycle

    lifecycle.complete()
    lifecycle.fail(TerminationReason.FAILED_LLM)
    lifecycle.partial(TerminationReason.PARTIAL_TIMEOUT)
    lifecycle.cancel()
    lifecycle.complete()

    assert lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert lifecycle.state.termination_reason is TerminationReason.COMPLETED


@pytest.mark.asyncio
async def test_the_answer_gate_may_relabel_a_partial_stop_but_not_change_its_status(
    execution: AgentExecution,
) -> None:
    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    lifecycle = handle.lifecycle

    lifecycle.partial(TerminationReason.PARTIAL_MAX_TOTAL_STEPS)
    lifecycle.partial(TerminationReason.QUALITY_GATE_EXHAUSTED)
    lifecycle.partial(TerminationReason.PARTIAL_TIMEOUT)

    assert lifecycle.state.status is AgentExecutionStatus.PARTIAL
    assert lifecycle.state.termination_reason is TerminationReason.QUALITY_GATE_EXHAUSTED


# ----------------------------------------------------------------------
# Every termination reason has a user-facing message
# ----------------------------------------------------------------------


def test_every_termination_reason_has_a_message() -> None:
    unmapped = [reason for reason in TerminationReason if reason not in TERMINATION_MESSAGES]
    assert unmapped == [], f"TerminationReason without a message: {unmapped}"

    empty = [
        reason
        for reason, message in TERMINATION_MESSAGES.items()
        if reason is not TerminationReason.COMPLETED and not message.strip()
    ]
    assert empty == []


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ClientRequestTooLargeError(requested=8882, limit=8000), PROVIDER_LIMIT_MESSAGE),
        (ClientRateLimitError(), PROVIDER_RATE_LIMITED_MESSAGE),
        (ClientTimeoutError(), PROVIDER_TIMEOUT_MESSAGE),
        (TimeoutError(), PROVIDER_TIMEOUT_MESSAGE),
        (ClientServiceUnavailableError(), PROVIDER_UNAVAILABLE_MESSAGE),
        (ClientConnectionError(), PROVIDER_UNAVAILABLE_MESSAGE),
        (ClientAuthenticationError(), PROVIDER_UNAVAILABLE_MESSAGE),
        (ClientProviderError(), PROVIDER_UNAVAILABLE_MESSAGE),
    ],
)
def test_provider_failures_get_specific_messages(error: Exception, message: str) -> None:
    assert llm_failure_message(error) == message


def test_an_answer_cut_off_at_the_output_cap_says_so() -> None:
    """Not "the provider is unavailable": it answered, at too great a length."""

    message = llm_failure_message(ClientOutputTruncatedError())

    assert message == OUTPUT_TRUNCATED_MESSAGE
    assert message == (
        "The response was too long and got cut off. Try asking for a shorter "
        "draft or one section at a time."
    )


def test_an_unusable_model_reply_is_not_called_a_provider_outage() -> None:
    assert llm_failure_message(ClientInvalidResponseError()) not in {
        PROVIDER_UNAVAILABLE_MESSAGE,
        PROVIDER_LIMIT_MESSAGE,
    }


# ----------------------------------------------------------------------
# 413: shrink once and retry
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_413_shrinks_the_request_once_and_retries(llm_client: AsyncMock) -> None:
    agent = LegalAgent(llm_client=llm_client)
    final = AgentDecision(decision_type=AgentDecisionType.FINAL, final_response="ok")
    llm_client.generate_structured.side_effect = [
        ClientRequestTooLargeError(requested=8882, limit=8000),
        final,
    ]
    long_history = tuple(
        MessageDTO(role=MessageRoleEnum.USER, content=f"older question {i} " + "x " * 600)
        for i in range(6)
    )
    request = AgentRequestDTO(
        conversation=ConversationDTO(
            messages=(*long_history, MessageDTO(role=MessageRoleEnum.USER, content=QUESTION)),
        ),
        instruction="Answer.",
        arguments={},
        context=_request().context,
    )

    decision = await agent._reason(request=request)

    assert decision is final
    first, second = (
        call.kwargs["request"] for call in llm_client.generate_structured.call_args_list
    )
    first_size = sum(len(message.content) for message in first.messages)
    second_size = sum(len(message.content) for message in second.messages)
    assert second_size < first_size
    # The latest user message survives both fits.
    assert second.messages[-1].content == QUESTION
    # max_tokens is always sent, so the provider counts what was reserved.
    assert second.inference.max_output_tokens is not None


@pytest.mark.asyncio
async def test_a_second_413_is_raised_as_a_typed_error(llm_client: AsyncMock) -> None:
    agent = LegalAgent(llm_client=llm_client)
    llm_client.generate_structured.side_effect = [
        ClientRequestTooLargeError(requested=8882, limit=8000),
        ClientRequestTooLargeError(requested=8100, limit=8000),
    ]

    with pytest.raises(ClientRequestTooLargeError):
        await agent._reason(request=_request())

    assert llm_client.generate_structured.await_count == 2


@pytest.mark.parametrize(
    "text",
    [
        "Section 2(1)(ta) of the IT Act 2000 defines electronic signature.",
        "Under s. 43 the penalty applies.",
        "Under clause 7 of the uploaded lease, either party may terminate.",
        "Per the attached contract, notice is 30 days.",
        "As stated [1], the right exists.",
        "Sources: Constitution of India.",
    ],
)
def test_library_style_citations_are_refused_as_general_knowledge(text: str) -> None:
    from agentic.agents.runtime.continuation import _cites_sources

    assert _cites_sources(text)


def test_the_article_21_answer_itself_is_not_a_citation() -> None:
    from agentic.agents.runtime.continuation import _cites_sources

    assert not _cites_sources(GK_BODY)


@pytest.mark.asyncio
async def test_a_request_with_an_upload_never_takes_the_general_knowledge_path(
    execution: AgentExecution,
    llm_client: AsyncMock,
) -> None:
    from dataclasses import replace

    from core.dto.tool import ToolFileDTO

    # Seed, then A1's one corrective retrieval: both find nothing.
    continuation = _continuation(
        tool_results=[_search_result(NO_RESULTS_CONTENT), _search_result(NO_RESULTS_CONTENT)],
        evaluation=_evaluation(relevance=0.9),
    )
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response="Either party may terminate on notice.",
    )
    request = _request()
    upload = MagicMock(spec=ToolFileDTO)
    request = replace(request, context=replace(request.context, uploaded_files=(upload,)))

    handle = await execution.start(agent_id=AGENT_ID, request=request)
    await continuation.seed_evidence(handle=handle)
    initial = await handle.reason()
    await continuation.execute(handle=handle, initial_result=initial)

    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE
    assert not any(item.source_name == "runtime_feedback" for item in handle.reasoning_context)
