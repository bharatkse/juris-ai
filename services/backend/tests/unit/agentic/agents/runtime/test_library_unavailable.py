"""
RAG off (AgentContinuationService(library_available=False), rag.enabled in
the runtime settings): no seed retrieval, every question is a library miss,
and the evidence-scoring checks (embedding relevance, groundedness,
corrective retrieval) are skipped by design: the evaluator is not called.
The invented-citation check still applies, and so does the no-sources rule
when there is no evidence at all. With RAG on, an answer the gate can't
score is still rejected, as before.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.agents.runtime.continuation import (
    LIBRARY_DISABLED_LABEL,
    LIBRARY_DISABLED_NOTE,
    NO_SOURCES_ANSWER_MESSAGE,
    UNVERIFIED_ANSWER_MESSAGE,
    AgentContinuationService,
)
from agentic.agents.runtime.execution import AgentExecution
from agentic.agents.runtime.lifecycle.termination import AgentExecutionStatus, TerminationReason
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.evaluation.answer import AnswerQualityPolicy
from agentic.policy.guard import AgentPolicyGuard
from agentic.policy.tool_permission import ToolPermissionGuard
from agentic.tools.result import ToolEvidence, ToolResult
from core.enums import AnswerBasisEnum
from tests.unit.agentic.agents.runtime.test_no_evidence_and_lifecycle import (  # noqa: F401
    AGENT_ID,
    GK_BODY,
    _evaluation,
    _request,
    execution,
    llm_client,
)


def _continuation(*, library_available: bool, unscored: bool = True) -> AgentContinuationService:
    tools = MagicMock()
    tools.execute = AsyncMock(
        return_value=ToolResult(
            tool_name="web_research",
            success=True,
            content="Article 21: protection of life and personal liberty.",
            evidence=(ToolEvidence(content="Article 21 ...", score=0.9, source="web"),),
            error=None,
        )
    )
    evaluator = AsyncMock()
    evaluator.evaluate.return_value = _evaluation(relevance=0.0, unavailable=unscored)
    return AgentContinuationService(
        tool_execution_service=tools,
        collaboration_bus=MagicMock(),
        answer_evaluator=evaluator,
        answer_quality_policy=AnswerQualityPolicy(
            require_evidence=True,
            allow_general_knowledge=True,
        ),
        agent_policy_guard=AgentPolicyGuard(tool_permission_guard=ToolPermissionGuard()),
        compliance_log=AsyncMock(),
        no_evidence_tool_steps=2,
        evidence_coverage_judge=MagicMock(covers=AsyncMock(side_effect=AssertionError)),
        library_available=library_available,
    )


@pytest.mark.asyncio
async def test_without_a_library_the_seed_searches_nothing_and_marks_a_miss(
    execution: AgentExecution,  # noqa: F811
) -> None:
    continuation = _continuation(library_available=False)

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    budget_before = handle.lifecycle.state.tool_call_count

    await continuation.seed_evidence(handle=handle)

    assert handle.evidence_coverage == "miss"
    # The model is told search is disabled, not that the library was searched.
    assert [item.content for item in handle.reasoning_context] == [LIBRARY_DISABLED_NOTE]
    continuation._tool_execution_service.execute.assert_not_awaited()
    continuation._evidence_coverage_judge.covers.assert_not_awaited()
    assert handle.lifecycle.state.tool_call_count == budget_before


@pytest.mark.asyncio
async def test_without_a_library_a_general_knowledge_answer_is_accepted_without_scoring(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    continuation = _continuation(library_available=False)
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=GK_BODY,
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    result = await continuation.execute(handle=handle, initial_result=await handle.reason())

    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    # No label in the text; answer_basis marks it (clients show the label).
    answer = handle.lifecycle.state.partial_response
    assert answer == GK_BODY
    assert LIBRARY_DISABLED_LABEL not in answer
    summary = result.evaluation_summary
    assert summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE
    assert summary.verified is True
    assert summary.relevance is None
    continuation._answer_evaluator.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_without_a_library_a_general_knowledge_answer_that_cites_is_still_replaced(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    continuation = _continuation(library_available=False)
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=f"{GK_BODY} (Constitution of India, p. 12) [1]",
    )

    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    await continuation.seed_evidence(handle=handle)
    result = await continuation.execute(handle=handle, initial_result=await handle.reason())

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("library_available", "accepted"),
    [(False, True), (True, False)],
    ids=["rag_off_accepts_tool_evidence_unscored", "rag_on_rejects_as_before"],
)
async def test_an_unscored_answer_with_evidence(
    library_available: bool,
    accepted: bool,
    execution: AgentExecution,  # noqa: F811
) -> None:
    continuation = _continuation(library_available=library_available)
    handle = await execution.start(agent_id=AGENT_ID, request=_request())
    handle.evidence_coverage = "unknown"
    handle.extend_reasoning_context(
        context=(
            SimpleNamespace(
                content="Article 21 ...", source_name="web_research", score=0.9, metadata={}
            ),
        ),
    )
    final = AgentDecision(decision_type=AgentDecisionType.FINAL, final_response=GK_BODY)

    gated, summary = await continuation._gate_final(
        handle=handle,
        result=SimpleNamespace(decision=final),
    )

    if accepted:
        assert gated is None
        assert summary.verified is True
        assert summary.answer_basis is AnswerBasisEnum.TOOL_EVIDENCE
        assert summary.relevance is None
        continuation._answer_evaluator.evaluate.assert_not_awaited()
    else:
        assert gated is not None
        assert handle.lifecycle.state.partial_response == UNVERIFIED_ANSWER_MESSAGE
