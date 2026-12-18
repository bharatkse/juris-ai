"""
chat.provisional_stream on /chat/stream (agentic/orchestration/provisional.py):
progress events, the PII-redacted draft before the final checks, and a
`correction` only when the checks change the text. Also the `progress`
chunks (JA-125) sent whether the setting is on or off.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.execution.aggregation.response import ResponseAggregator
from agentic.execution.executor import Executor
from agentic.execution.validation.response import ResponseValidator
from agentic.guardrails.schemas import GuardrailActionEnum, GuardrailReviewResult
from agentic.orchestration.orchestrator import AIOrchestrator
from agentic.orchestration.provisional import ProvisionalStream, forward_while_running
from core.dto.planning import ExecutionPlanDTO, ExecutionStepDTO
from core.enums import AgentTypeEnum, ExecutionModeEnum, IntentEnum
from core.runtime_config import RuntimeConfig
from core.stream_events import (
    DraftAnswer,
    publish_draft,
    publish_progress,
    stream_event_scope,
)
from tests.builders.agentic.orchestrator import build_orchestrator_request
from tests.unit.agentic.orchestration.test_orchestrator import (
    _mock_compliance_log,
    build_failed_execution_result,
    build_success_execution_result,
)

ONE_STEP = (ExecutionStepDTO(id="s1", agent=AgentTypeEnum.LEGAL, instruction="answer"),)


def _redact(text: str) -> str:
    return text.replace("ABCDE1234F", "[REDACTED:IN_PAN]")


def _orchestrator(
    *,
    drafts: list[list[str]],
    results: list,
    reviews: list[GuardrailReviewResult],
    provisional: bool = True,
    steps: tuple[ExecutionStepDTO, ...] = ONE_STEP,
) -> AIOrchestrator:
    """
    An orchestrator whose executor publishes ``drafts[i]`` (as the agent
    runtime does from _gate_final) and then returns ``results[i]``, one per
    attempt; the guardrails' PII pass is _redact().
    """

    planner = MagicMock()
    planner.create_plan = AsyncMock(
        return_value=ExecutionPlanDTO(
            intent=IntentEnum.GENERAL,
            mode=ExecutionModeEnum.SEQUENTIAL,
            steps=steps,
        )
    )

    attempts = iter(zip(drafts, results, strict=True))

    async def execute(**_kwargs):
        texts, result = next(attempts)
        publish_progress("searching")
        for text in texts:
            publish_draft(text, evidence=("evidence passage",))
            await asyncio.sleep(0)
        return result

    executor = MagicMock(spec=Executor)
    executor.execute = AsyncMock(side_effect=execute)

    authorization = MagicMock()
    authorization.authorize_request = AsyncMock()

    guardrails = MagicMock()
    guardrails.review = AsyncMock(side_effect=reviews)
    guardrails.redact_pii = AsyncMock(
        side_effect=lambda *, content, evidence_text: _redact(content)
    )

    async def config() -> RuntimeConfig:
        return RuntimeConfig(chat_provisional_stream=provisional)

    return AIOrchestrator(
        planner=planner,
        executor=executor,
        validator=ResponseValidator(),
        aggregator=ResponseAggregator(),
        authorization=authorization,
        guardrails=guardrails,
        compliance_log=_mock_compliance_log(),
        guardrail_max_regenerate_attempts=1,
        runtime_config=config,
    )


async def _collect(orchestrator: AIOrchestrator) -> list:
    return [
        chunk
        async for chunk in orchestrator.stream(
            request=build_orchestrator_request(),
            action_workflow_service=MagicMock(),
        )
    ]


def _without_progress(chunks: list) -> list:
    """The chunks chat.provisional_stream governs: all but `progress` ones."""

    return [chunk for chunk in chunks if chunk.event != "progress"]


def _phases(chunks: list) -> list[str]:
    return [chunk.metadata["phase"] for chunk in chunks if chunk.event == "progress"]


def _kinds(chunks: list) -> list[str]:
    out = []
    for chunk in _without_progress(chunks):
        if chunk.is_final:
            out.append("final")
        elif chunk.event == "correction":
            out.append(f"correction:{chunk.metadata['reason']}")
        else:
            status = chunk.metadata["status"]
            out.append(f"{status}:{chunk.metadata['phase']}" if status == "working" else status)
    return out


def _clean(text: str) -> GuardrailReviewResult:
    return GuardrailReviewResult(content=text, action=GuardrailActionEnum.NONE)


@pytest.mark.asyncio
async def test_setting_off_streams_reviewed_slices_only() -> None:
    answer = "Article 21 protects life and personal liberty."
    orchestrator = _orchestrator(
        drafts=[[answer]],
        results=[build_success_execution_result(content=answer)],
        reviews=[_clean(answer)],
        provisional=False,
    )

    chunks = _without_progress(await _collect(orchestrator))

    assert {chunk.metadata.get("status") for chunk in chunks[:-1]} == {"streaming"}
    assert all(chunk.metadata["mode"] == "delta" for chunk in chunks[:-1])
    assert "".join(chunk.content for chunk in chunks[:-1]) == answer
    orchestrator._guardrails.redact_pii.assert_not_awaited()


@pytest.mark.asyncio
async def test_draft_is_sent_redacted_before_the_checks_and_not_resent_when_they_agree() -> None:
    draft = "The PAN ABCDE1234F belongs to the appellant."
    reviewed = _redact(draft)
    orchestrator = _orchestrator(
        drafts=[[draft]],
        results=[build_success_execution_result(content=draft)],
        reviews=[
            GuardrailReviewResult(content=reviewed, action=GuardrailActionEnum.REDACTED),
        ],
    )

    chunks = _without_progress(await _collect(orchestrator))

    assert _kinds(chunks) == [
        "working:planning",
        "working:answering",
        "working:searching",
        "provisional",
        "working:checking",
        "final",
    ]
    provisional = chunks[3]
    assert provisional.content == reviewed
    assert provisional.metadata == {"status": "provisional", "mode": "snapshot"}
    assert all("ABCDE1234F" not in chunk.content for chunk in chunks)
    orchestrator._guardrails.redact_pii.assert_awaited_once_with(
        content=draft,
        evidence_text="evidence passage",
    )
    # What is persisted is the reviewed text, as before.
    assert chunks[-1].response.content == reviewed
    assert chunks[-1].content == ""


@pytest.mark.asyncio
async def test_a_draft_the_gate_replaced_is_corrected() -> None:
    draft = "An answer the groundedness judge rejects."
    replaced = "I couldn't verify an answer to this question against the sources."
    orchestrator = _orchestrator(
        drafts=[[draft]],
        results=[build_success_execution_result(content=replaced)],
        reviews=[_clean(replaced)],
    )

    chunks = await _collect(orchestrator)

    assert _kinds(chunks)[-2:] == ["correction:answer_replaced", "final"]
    correction = chunks[-2]
    assert correction.content == replaced
    assert correction.metadata == {
        "status": "corrected",
        "mode": "snapshot",
        "reason": "answer_replaced",
    }


@pytest.mark.asyncio
async def test_a_retry_draft_replaces_the_first_and_needs_no_correction() -> None:
    first, second = "First draft.", "Second, corrected-by-retrieval draft."
    orchestrator = _orchestrator(
        drafts=[[first, second]],
        results=[build_success_execution_result(content=second)],
        reviews=[_clean(second)],
    )

    chunks = await _collect(orchestrator)

    provisional = [
        chunk.content for chunk in chunks if chunk.metadata.get("status") == "provisional"
    ]
    assert provisional == [first, second]
    assert not any(chunk.event == "correction" for chunk in chunks)


@pytest.mark.asyncio
async def test_more_redaction_in_the_full_review_is_a_correction() -> None:
    draft = "Contact the clerk at clerk@example.com."
    reviewed = "Contact the clerk at [REDACTED:EMAIL_ADDRESS]."
    orchestrator = _orchestrator(
        drafts=[[draft]],
        results=[build_success_execution_result(content=draft)],
        reviews=[GuardrailReviewResult(content=reviewed, action=GuardrailActionEnum.REDACTED)],
    )

    chunks = await _collect(orchestrator)

    assert _kinds(chunks)[-2:] == ["correction:redacted", "final"]
    assert chunks[-2].content == reviewed


@pytest.mark.asyncio
async def test_a_blocked_draft_is_withdrawn_then_replaced_by_the_refusal() -> None:
    blocked = GuardrailReviewResult(content="x", action=GuardrailActionEnum.BLOCKED)
    orchestrator = _orchestrator(
        drafts=[["Harmful draft 1."], ["Harmful draft 2."]],
        results=[
            build_success_execution_result(content="Harmful draft 1."),
            build_success_execution_result(content="Harmful draft 2."),
        ],
        reviews=[blocked, blocked],
    )

    chunks = await _collect(orchestrator)
    kinds = _kinds(chunks)

    assert "correction:revising" in kinds
    assert kinds.index("correction:revising") < kinds.index("working:revising")
    assert kinds[-2:] == ["correction:blocked", "final"]
    assert chunks[-2].content == chunks[-1].content
    assert "not able to provide a response" in chunks[-1].content


@pytest.mark.asyncio
async def test_a_turn_without_an_answer_corrects_the_draft_to_the_fallback() -> None:
    orchestrator = _orchestrator(
        drafts=[["A draft that never became the answer."]],
        results=[build_failed_execution_result()],
        reviews=[],
    )

    chunks = await _collect(orchestrator)

    assert _kinds(chunks)[-2:] == ["correction:no_answer", "final"]
    assert chunks[-2].content == chunks[-1].content


@pytest.mark.asyncio
async def test_multi_step_plans_send_progress_but_no_drafts() -> None:
    answer = "Combined answer."
    steps = (
        *ONE_STEP,
        ExecutionStepDTO(id="s2", agent=AgentTypeEnum.CONTRACT, instruction="review"),
    )
    orchestrator = _orchestrator(
        drafts=[["Legal draft.", "Contract draft."]],
        results=[build_success_execution_result(content=answer)],
        reviews=[_clean(answer)],
        steps=steps,
    )

    chunks = await _collect(orchestrator)

    assert "provisional" not in _kinds(chunks)
    streamed = [chunk for chunk in chunks if chunk.metadata.get("status") == "streaming"]
    assert "".join(chunk.content for chunk in streamed) == answer


def test_publishing_outside_a_scope_is_a_no_op() -> None:
    publish_draft("text")
    publish_progress("planning")

    with stream_event_scope() as sink:
        publish_draft("   ")
        publish_draft("draft", evidence=("e",))
        assert sink.drain() == [DraftAnswer(text="draft", evidence=("e",))]


@pytest.mark.asyncio
async def test_closing_the_stream_early_cancels_the_running_execution() -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def work() -> str:
        publish_progress("searching")
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return "never"

    guardrails = MagicMock()
    with stream_event_scope() as sink:
        chunks = forward_while_running(
            work(),
            sink=sink,
            provisional=ProvisionalStream(guardrails=guardrails),
            result=[],
        )
        first = await anext(chunks)
        assert first.event == "progress"
        assert first.metadata == {"phase": "searching"}
        await chunks.aclose()

    assert started.is_set()
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_an_execution_error_propagates_after_its_events() -> None:
    async def work() -> str:
        publish_progress("searching")
        raise RuntimeError("graph failed")

    with stream_event_scope() as sink:
        received = []
        with pytest.raises(RuntimeError, match="graph failed"):
            async for chunk in forward_while_running(
                work(),
                sink=sink,
                provisional=ProvisionalStream(guardrails=MagicMock()),
                result=[],
            ):
                received.append(chunk)

    assert [(chunk.event, chunk.metadata["phase"]) for chunk in received] == [
        ("progress", "searching"),
        ("message", "searching"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("provisional", [False, True])
async def test_progress_chunks_are_sent_whatever_the_setting(provisional: bool) -> None:
    answer = "Article 21 protects life and personal liberty."
    orchestrator = _orchestrator(
        drafts=[[answer]],
        results=[build_success_execution_result(content=answer)],
        reviews=[_clean(answer)],
        provisional=provisional,
    )

    chunks = await _collect(orchestrator)

    # planning, then the agent answering (drafting), its library search,
    # and the answer checks (reviewing); the first before any other work.
    assert _phases(chunks) == ["planning", "drafting", "searching", "reviewing"]
    assert chunks[0].event == "progress"
    assert chunks[0].metadata == {"phase": "planning"}
    assert all(chunk.content == "" for chunk in chunks if chunk.event == "progress")
    # The final answer is unchanged.
    assert chunks[-1].is_final and chunks[-1].response.content == answer


@pytest.mark.asyncio
async def test_progress_chunks_without_the_setting_add_no_message_events() -> None:
    answer = "Answer."
    orchestrator = _orchestrator(
        drafts=[[answer]],
        results=[build_success_execution_result(content=answer)],
        reviews=[_clean(answer)],
        provisional=False,
    )

    chunks = await _collect(orchestrator)

    assert not any(chunk.metadata.get("status") in {"working", "provisional"} for chunk in chunks)
    orchestrator._guardrails.redact_pii.assert_not_awaited()
