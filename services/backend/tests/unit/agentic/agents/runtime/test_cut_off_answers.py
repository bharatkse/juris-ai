"""
An answer that looks cut off is written once more as plain text, before
anything is published or judged; the rewrite goes through every check. Cut
off again, it is shown and marked. Through the real AgentExecution,
LegalAgent and AgentContinuationService; only the LLM's replies, the search
and the scores are fixed.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any
from unittest.mock import AsyncMock

import pytest

from agentic.agents.base import UNFINISHED_ANSWER_TAG
from agentic.agents.runtime.continuation import (
    UNVERIFIED_ANSWER_MESSAGE,
    AgentContinuationResult,
    AgentContinuationService,
)
from agentic.agents.runtime.execution import AgentExecution, AgentExecutionHandle
from agentic.agents.runtime.lifecycle.budget import AgentExecutionBudget
from agentic.agents.runtime.lifecycle.guard import BudgetGuard
from agentic.agents.runtime.lifecycle.termination import AgentExecutionStatus
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.evaluation.answer import AnswerEvaluationResult, GroundednessResult
from agentic.evaluation.evidence_coverage import EvidenceCoverageJudge
from core.completion import note_completion
from core.deadline import deadline_within
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO
from core.enums import AnswerBasisEnum, AnswerCompletenessEnum, MessageRoleEnum
from core.exceptions.client import ClientRateLimitError
from core.stream_events import DraftAnswer, stream_event_scope
from tests.unit.agentic.agents.runtime.test_no_evidence_and_lifecycle import (  # noqa: F401
    AGENT_ID,
    _continuation,
    _evaluation,
    _grounded,
    _request,
    _search_result,
    execution,
    llm_client,
)

MODEL = "openai/gpt-oss-120b"
SOURCE = (
    "No person shall:\n(a) access the computer without permission;\n(b) download its data;\n"
    "(c) introduce a virus into it;\n(d) damage the computer."
)
WHOLE = "Nobody may access, copy, infect or damage a computer without permission."
CUT = "Nobody may access, copy, infect or"
CUT_AGAIN = "Nobody may access the computer, download its data, introduce a virus into it or"
SHORT = "The acts are:\n- access to the computer without permission"
LONGER_SHORT = f"{SHORT}\n- download of its data"


class _Turn:
    """One agent step: a FINAL decision, then the rewrites the LLM gives."""

    def __init__(self, execution: AgentExecution, llm: AsyncMock) -> None:  # noqa: F811
        self.execution = execution
        self.llm = llm
        self.drafts: list[str] = []
        self.handle: AgentExecutionHandle | None = None
        self.continuation: AgentContinuationService | None = None

    async def run(
        self,
        first: str,
        *rewrites: str | Exception,
        finish_reasons: tuple[str, ...] = (),
        covered: bool = True,
        evaluation: Any = None,
        drafting: bool = False,
    ) -> AgentContinuationResult:
        reasons = iter((*finish_reasons, *["stop"] * 9))

        def note() -> str:
            reason = next(reasons)
            note_completion(provider="groq", model=MODEL, finish_reason=reason)
            return reason

        async def decide(**_: object) -> AgentDecision:
            note()
            return AgentDecision(decision_type=AgentDecisionType.FINAL, final_response=first)

        texts = iter((first, *rewrites) if drafting else rewrites)

        async def write(*, request: LLMRequestDTO) -> LLMResponseDTO:
            text = next(texts)
            if isinstance(text, Exception):
                raise text
            return LLMResponseDTO(content=text, provider="groq", model=MODEL, finish_reason=note())

        self.llm.generate_structured = AsyncMock(side_effect=decide)
        self.llm.generate = AsyncMock(side_effect=write)
        self.continuation = _continuation(
            tool_results=[_search_result(SOURCE)] * 12,
            evaluation=evaluation or (_grounded() if covered else _evaluation(relevance=0.9)),
            judge=EvidenceCoverageJudge(
                judge=AsyncMock(return_value=f'{{"covered": {str(covered).lower()}, "reason": ""}}')
            ),
        )
        request = _request()
        if drafting:
            request = dataclasses.replace(request, metadata={"intent": "drafting"})
        self.handle = await self.execution.start(agent_id=AGENT_ID, request=request)

        with stream_event_scope() as sink:
            if drafting:
                result = await self.continuation.draft_document(handle=self.handle)
            else:
                await self.continuation.seed_evidence(handle=self.handle)
                result = await self.continuation.execute(
                    handle=self.handle, initial_result=await self.handle.reason()
                )
            self.drafts = [e.text for e in sink.drain() if isinstance(e, DraftAnswer)]
        return result

    @property
    def answer(self) -> str | None:
        assert self.handle is not None
        return self.handle.lifecycle.state.partial_response

    @property
    def judged(self) -> list[str]:
        assert self.continuation is not None
        evaluate = self.continuation._answer_evaluator.evaluate
        return [call.kwargs["answer"] for call in evaluate.await_args_list]


@pytest.fixture
def turn(execution: AgentExecution, llm_client: AsyncMock) -> _Turn:  # noqa: F811
    return _Turn(execution, llm_client)


async def test_a_whole_answer_costs_no_extra_call(turn: _Turn) -> None:
    result = await turn.run(WHOLE)

    assert turn.answer == WHOLE
    assert result.evaluation_summary.completeness is None
    assert result.evaluation_summary.groundedness == 0.9
    assert turn.handle.cut_off_signals == []
    turn.llm.generate.assert_not_awaited()


@pytest.mark.parametrize("covered", [True, False], ids=["from the library", "general knowledge"])
async def test_the_rewrite_replaces_a_cut_off_answer_everywhere(turn: _Turn, covered: bool) -> None:
    result = await turn.run(CUT, WHOLE, covered=covered)

    assert turn.answer == result.result.decision.final_response == WHOLE
    assert turn.drafts == [WHOLE]  # the cut-off one was never published
    assert turn.judged == [WHOLE]  # nor judged
    summary = result.evaluation_summary
    assert summary.completeness is None
    assert summary.groundedness == (0.9 if covered else None)
    assert turn.handle.cut_off_signals == ["connecting_word"]
    assert turn.handle.completion.model == MODEL


async def test_the_rewrite_is_plain_text_with_the_evidence_and_no_untrusted_system_text(
    turn: _Turn,
) -> None:
    await turn.run(CUT, WHOLE)

    request = turn.llm.generate.await_args.kwargs["request"]
    assert request.response_format is None and request.response_schema is None
    system = [m.content for m in request.messages if m.role is MessageRoleEnum.SYSTEM]
    user = [m.content for m in request.messages if m.role is MessageRoleEnum.USER]
    assert not any(CUT in text or "introduce a virus" in text for text in system)
    assert any("introduce a virus" in text for text in user)
    assert any(f"<{UNFINISHED_ANSWER_TAG}>\n{CUT}" in text for text in user)
    assert "words" not in system[0]


async def test_an_answer_cut_off_twice_is_shown_and_marked_incomplete(turn: _Turn) -> None:
    result = await turn.run(CUT, CUT_AGAIN)

    assert turn.answer == CUT_AGAIN
    summary = result.evaluation_summary
    assert summary.completeness is AnswerCompletenessEnum.INCOMPLETE
    assert summary.groundedness is None and summary.verified
    assert turn.handle.cut_off_signals == ["connecting_word", "connecting_word"]
    assert turn.llm.generate.await_count == 1


async def test_the_longer_of_two_cut_off_answers_is_kept(turn: _Turn) -> None:
    await turn.run(CUT_AGAIN, CUT, finish_reasons=("stop", "length"))

    assert turn.answer == CUT_AGAIN
    assert turn.handle.completion.finish_reason == "stop"


async def test_a_list_short_twice_is_a_note_and_keeps_its_score(turn: _Turn) -> None:
    result = await turn.run(SHORT, LONGER_SHORT)

    assert turn.answer == LONGER_SHORT
    summary = result.evaluation_summary
    assert summary.completeness is AnswerCompletenessEnum.LIST_MAY_BE_SHORT
    assert summary.groundedness == 0.9
    assert turn.handle.cut_off_signals == ["short_list", "short_list"]
    assert turn.llm.generate.await_count == 1


async def test_a_short_list_is_not_replaced_by_an_unfinished_answer(turn: _Turn) -> None:
    result = await turn.run(SHORT, CUT_AGAIN)

    assert turn.answer == SHORT
    assert result.evaluation_summary.completeness is AnswerCompletenessEnum.LIST_MAY_BE_SHORT


async def test_a_failed_rewrite_keeps_the_answer(turn: _Turn) -> None:
    result = await turn.run(CUT, ClientRateLimitError())

    assert turn.answer == CUT
    assert turn.handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert result.evaluation_summary.completeness is AnswerCompletenessEnum.INCOMPLETE
    assert turn.handle.completion.finish_reason == "stop"


async def test_no_time_for_a_rewrite_marks_the_answer(turn: _Turn) -> None:
    with deadline_within(20):  # 15 s for a call and 10 s for the checks after it
        result = await turn.run(CUT)

    assert turn.answer == CUT
    assert result.evaluation_summary.completeness is AnswerCompletenessEnum.INCOMPLETE
    turn.llm.generate.assert_not_awaited()


async def test_no_budget_for_a_rewrite_does_not_end_the_step(turn: _Turn) -> None:
    budget = AgentExecutionBudget(max_iterations=1)
    turn.execution._agent_budget = budget
    turn.execution._budget_guard = BudgetGuard(budget)

    result = await turn.run(CUT)

    assert turn.answer == CUT
    assert turn.handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert result.evaluation_summary.completeness is AnswerCompletenessEnum.INCOMPLETE


async def test_there_is_one_rewrite_even_when_the_gate_asks_again(turn: _Turn) -> None:
    """The rewrite fails the gate, the model answers again, and is cut off again."""

    poor = AnswerEvaluationResult(
        groundedness=0.1,
        relevance=0.1,
        completeness=0.1,
        correctness=None,
        citation_precision=0.0,
        citation_coverage=0.0,
        groundedness_detail=GroundednessResult(score=0.1, applicable=True),
    )
    result = await turn.run(CUT, WHOLE, evaluation=poor)

    assert turn.llm.generate.await_count == 1
    # An answer the gate rejects is replaced as ever, never shown as incomplete.
    assert turn.answer == UNVERIFIED_ANSWER_MESSAGE
    assert result.evaluation_summary.completeness is None


@pytest.mark.parametrize("second", ["length", "stop"])
async def test_a_drafted_document_that_used_all_its_tokens(turn: _Turn, second: str) -> None:
    """Saved as a whole answer before: 4,504 characters, stopped at the cap."""

    draft = "RENT AGREEMENT\n\n1. The rent is Rs. [amount].\n2. The term is one year."
    result = await turn.run(
        draft, f"{draft}\n3. Signed.", finish_reasons=("length", second), drafting=True
    )

    system = turn.llm.generate.await_args.kwargs["request"].messages[0].content
    assert "under 1024 words" in system  # the same length would be cut again
    assert turn.llm.generate.await_count == 2
    summary = result.evaluation_summary
    expected = AnswerCompletenessEnum.INCOMPLETE if second == "length" else None
    assert summary.completeness is expected
    assert summary.answer_basis is AnswerBasisEnum.LIBRARY


async def test_a_detection_is_logged_with_its_signal_and_model_and_never_the_text(
    turn: _Turn, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    await turn.run(CUT, CUT_AGAIN)

    records = [r for r in caplog.records if getattr(r, "operation", "") == "answer_cut_off"]
    assert [(r.signal, r.provider, r.model, r.rewritten) for r in records] == [
        ("connecting_word", "groq", MODEL, False),
        ("connecting_word", "groq", MODEL, True),
    ]
    everything = " ".join(str(vars(record)) for record in caplog.records)
    assert "Nobody may" not in everything
