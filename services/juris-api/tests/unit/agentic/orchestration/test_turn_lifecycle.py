"""
AIOrchestrator with chat.turn_lifecycle on (messages-design §4.2, R24):
stream() emits a `prepared` chunk carrying the reviewed answer before any
of its text, with chat.provisional_stream off and on; each run gets its
own execution id; resume() hands the paused run's ids to the executor.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.guardrails.schemas import GuardrailActionEnum, GuardrailReviewResult
from agentic.orchestration.orchestrator import AIOrchestrator
from core.dto.agent_action import ProposalAnswer
from core.runtime_config import RuntimeConfig, runtime_config_scope
from tests.builders.agentic.orchestrator import build_orchestrator_request
from tests.unit.agentic.orchestration.test_orchestrator import (
    build_failed_execution_result,
    build_success_execution_result,
    orchestrator,  # noqa: F401 -- fixture
)
from tests.unit.agentic.orchestration.test_provisional_stream import (
    _collect,
    _orchestrator,
    _redact,
)

ANSWER = "Article 21 protects life and personal liberty."


def _with_config(target: AIOrchestrator, **settings: bool) -> AIOrchestrator:
    async def config() -> RuntimeConfig:
        return RuntimeConfig(**settings)

    target._runtime_config = config
    return target


def _clean(text: str) -> GuardrailReviewResult:
    return GuardrailReviewResult(content=text, action=GuardrailActionEnum.NONE)


@pytest.mark.asyncio
async def test_prepared_comes_before_the_answer_slices() -> None:
    streaming = _with_config(
        _orchestrator(
            drafts=[[ANSWER]],
            results=[build_success_execution_result(content=ANSWER)],
            reviews=[_clean(ANSWER)],
            provisional=False,
        ),
        chat_turn_lifecycle=True,
    )

    chunks = await _collect(streaming)

    kinds = [chunk.kind for chunk in chunks]
    assert kinds.count("prepared") == 1
    prepared_at = kinds.index("prepared")
    prepared = chunks[prepared_at]
    assert prepared.is_final is False
    assert prepared.content == ""
    assert prepared.response is not None
    assert prepared.response.content == ANSWER
    # Every slice of the answer comes after it; the final chunk last.
    slices = [i for i, c in enumerate(chunks) if c.metadata.get("status") == "streaming"]
    assert slices and min(slices) > prepared_at
    assert chunks[-1].is_final is True
    assert chunks[-1].response == prepared.response


@pytest.mark.asyncio
async def test_prepared_comes_after_the_draft_and_before_the_correction() -> None:
    """chat.provisional_stream on: the draft is sent first; the save point
    precedes the correction."""

    draft = "An answer the groundedness judge rejects."
    replaced = "I couldn't verify an answer to this question against the sources."
    streaming = _with_config(
        _orchestrator(
            drafts=[[draft]],
            results=[build_success_execution_result(content=replaced)],
            reviews=[_clean(replaced)],
        ),
        chat_turn_lifecycle=True,
        chat_provisional_stream=True,
    )

    chunks = await _collect(streaming)

    labels = [
        "prepared"
        if c.kind == "prepared"
        else "final"
        if c.is_final
        else "correction"
        if c.event == "correction"
        else c.metadata.get("status")
        for c in chunks
    ]
    assert labels.index("provisional") < labels.index("prepared")
    assert labels[-3:] == ["prepared", "correction", "final"]
    assert chunks[labels.index("prepared")].response.content == replaced


@pytest.mark.asyncio
async def test_prepared_carries_the_reviewed_text_with_provisional_on() -> None:
    draft = "The PAN ABCDE1234F belongs to the appellant."
    reviewed = _redact(draft)
    streaming = _with_config(
        _orchestrator(
            drafts=[[draft]],
            results=[build_success_execution_result(content=draft)],
            reviews=[GuardrailReviewResult(content=reviewed, action=GuardrailActionEnum.REDACTED)],
        ),
        chat_turn_lifecycle=True,
        chat_provisional_stream=True,
    )

    chunks = await _collect(streaming)

    prepared = [c for c in chunks if c.kind == "prepared"]
    assert len(prepared) == 1
    assert prepared[0].response.content == reviewed


@pytest.mark.asyncio
@pytest.mark.parametrize("provisional", [False, True])
async def test_no_prepared_chunk_with_the_flag_off(provisional: bool) -> None:
    streaming = _with_config(
        _orchestrator(
            drafts=[[ANSWER]],
            results=[build_success_execution_result(content=ANSWER)],
            reviews=[_clean(ANSWER)],
            provisional=provisional,
        ),
        chat_turn_lifecycle=False,
        chat_provisional_stream=provisional,
    )

    chunks = await _collect(streaming)

    assert all(chunk.kind == "content" for chunk in chunks)


@pytest.mark.asyncio
async def test_each_run_gets_its_own_execution_id(
    orchestrator: AIOrchestrator,  # noqa: F811
) -> None:
    request = build_orchestrator_request()

    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=True)):
        await orchestrator.handle(request=request, action_workflow_service=MagicMock())
        await orchestrator.handle(request=request, action_workflow_service=MagicMock())

    contexts = [call.kwargs["context"] for call in orchestrator._executor.execute.await_args_list]
    first, second = (context.execution_id for context in contexts)
    assert first != second
    assert str(request.current_message_id) not in (first, second)
    assert len(first) == 32
    # The message id stays where it belongs.
    assert all(context.message_id == request.current_message_id for context in contexts)


@pytest.mark.asyncio
async def test_execution_id_is_the_message_id_with_the_flag_off(
    orchestrator: AIOrchestrator,  # noqa: F811
) -> None:
    request = build_orchestrator_request()

    await orchestrator.handle(request=request, action_workflow_service=MagicMock())

    context = orchestrator._executor.execute.await_args.kwargs["context"]
    assert context.execution_id == str(request.current_message_id)


@pytest.mark.asyncio
async def test_resume_hands_the_paused_runs_ids_to_the_executor(
    orchestrator: AIOrchestrator,  # noqa: F811
) -> None:
    orchestrator._executor.resume = AsyncMock(return_value=build_failed_execution_result())

    await orchestrator.resume(
        thread_id="thread-1",
        user_id="user_" + "c" * 32,
        conversation_id="conv_" + "d" * 32,
        plan=MagicMock(),
        approved=False,
        tool_result=None,
        proposal=ProposalAnswer(number=1, call_hash="hash"),
        action_workflow_service=MagicMock(),
        execution_id="e" * 32,
        message_id="msg_" + "f" * 32,
    )

    kwargs = orchestrator._executor.resume.await_args.kwargs
    assert kwargs["execution_id"] == "e" * 32
    assert kwargs["message_id"] == "msg_" + "f" * 32


@pytest.mark.asyncio
async def test_resume_without_ids_passes_none_on(
    orchestrator: AIOrchestrator,  # noqa: F811
) -> None:
    orchestrator._executor.resume = AsyncMock(return_value=build_failed_execution_result())

    await orchestrator.resume(
        thread_id="thread-1",
        user_id="user_" + "c" * 32,
        conversation_id="conv_" + "d" * 32,
        plan=MagicMock(),
        approved=False,
        tool_result=None,
        proposal=ProposalAnswer(number=1, call_hash="hash"),
        action_workflow_service=MagicMock(),
    )

    kwargs = orchestrator._executor.resume.await_args.kwargs
    assert "execution_id" not in kwargs
    assert "message_id" not in kwargs


def _record_spans(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    """Record each orchestrator span's attributes by span name."""

    import agentic.orchestration.orchestrator as module

    recorded: dict[str, dict] = {}
    real_span = module.span

    def recording_span(name: str, *, attributes: dict | None = None):
        recorded[name] = dict(attributes or {})
        return real_span(name, attributes=attributes)

    monkeypatch.setattr(module, "span", recording_span)
    return recorded


@pytest.mark.asyncio
async def test_orchestration_spans_carry_no_event_id(
    orchestrator: AIOrchestrator,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R25: the request id is `request.id` only, never `event.id`."""

    recorded = _record_spans(monkeypatch)
    request = build_orchestrator_request()

    await orchestrator.handle(request=request, action_workflow_service=MagicMock())
    await _collect(
        _orchestrator(
            drafts=[[ANSWER]],
            results=[build_success_execution_result(content=ANSWER)],
            reviews=[_clean(ANSWER)],
            provisional=False,
        )
    )

    for name in ("juris_agentic.orchestration", "juris_agentic.orchestration_stream"):
        assert name in recorded, name
        assert "event.id" not in recorded[name]
        assert "request.id" in recorded[name]
