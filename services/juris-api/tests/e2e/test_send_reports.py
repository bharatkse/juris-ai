"""
E2E: the user is always told that an approved message was sent, or may have
been. When the resumed step doesn't report it, a fixed sentence is added to the
answer (MCP-15).

The answer-quality gate runs for real here; its judge is the hermetic_llm stub.
"""

# ruff: noqa: F811 -- the fixtures are imported

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio

from adapters.clients.mcp.registry import MCPServerRegistry
from agentic.agents.base import BaseAgent
from agentic.agents.runtime.continuation import (
    UNVERIFIED_ANSWER_MESSAGE,
    AgentContinuationService,
)
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.guardrails.schemas import GuardrailActionEnum, GuardrailReviewResult
from agentic.guardrails.service import OutputGuardrailService
from agentic.orchestration.orchestrator import _GUARDRAIL_BLOCKED_MESSAGE, AIOrchestrator
from application.services.message import MessageService
from core.dto.clients.mcp import MCPCallOutcome
from core.exceptions.mcp import MCPOutcomeUnknownError, MCPToolCallError
from tests.e2e.hitl_helpers import (
    DRAFT,
    FINAL_ANSWER,
    final_decision,
    send_decision,
    sent_arguments,
)
from tests.e2e.test_resume_answers import (  # noqa: F401 -- fixtures
    SECOND,
    Turn,
    _fails_once,
    before_verdicts_were_saved,
    leaked,
    turn,
)

_REAL_GATE = AgentContinuationService._gate_final

EARLY_ANSWER = "The signature reminder for case 84021 to the client is ready to send."
SENT = f'Your email "{DRAFT["subject"]}" was sent.'
MAY_BE_SENT = (
    f'Your email "{DRAFT["subject"]}" may have been sent. Please check before trying again.'
)


def early_answer() -> AgentDecision:
    return AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        reason="Answering before the message is proposed.",
        final_response=EARLY_ANSWER,
    )


@pytest_asyncio.fixture
async def gated(turn: Turn, statute_evidence: list[str]) -> AsyncIterator[Turn]:
    """A turn whose answers go through the real quality gate."""

    with patch.object(AgentContinuationService, "_gate_final", _REAL_GATE):
        yield turn


async def _paused_after_a_rejected_answer(turn: Turn, judge: Any) -> str:
    """The gate rejects the first answer; the agent then proposes the email."""

    judge.groundedness = 0.0
    turn.decisions[:] = [early_answer(), send_decision(DRAFT)]
    return await turn.ask()


async def _contents(turn: Turn) -> list[str]:
    response = await turn._client.get(
        f"/api/v1/conversations/{turn._conversation_id}/messages", headers=turn._user["headers"]
    )
    assert response.status_code == 200, response.text
    return [item["content"] for item in response.json()["data"]["items"]]


def _times_said(contents: list[str], sentence: str) -> int:
    return sum(content.count(sentence) for content in contents)


@pytest.mark.requires_rag
@pytest.mark.parametrize("judge", ["passes", "down", "rejects"])
async def test_a_turn_paused_before_verdicts_were_saved_still_tells_of_the_send(
    gated: Turn, hermetic_llm: Any, judge: str
) -> None:
    """Its first answer is judged again, and the step can end with it."""

    with before_verdicts_were_saved():
        approval_id = await _paused_after_a_rejected_answer(gated, hermetic_llm)
    if judge == "passes":
        hermetic_llm.groundedness = 1.0
    hermetic_llm.groundedness_provider_down = judge == "down"

    # What the agent would say if the step got as far as the sent message.
    gated.decisions[:] = [final_decision()] * 6
    done = await gated.approve(approval_id)
    gated.decisions.clear()

    assert (done["resume_status"], done["send_outcome"]) == ("completed", "sent")
    assert len(gated.sent) == 1
    answer = (await gated.last())["content"]
    assert SENT in answer or answer == FINAL_ANSWER, answer


@pytest.mark.requires_rag
@pytest.mark.parametrize("judge", ["passes", "down"])
async def test_a_resume_takes_the_same_path_as_before_the_pause(
    gated: Turn, hermetic_llm: Any, statute_evidence: list[str], judge: str
) -> None:
    """
    The rejected answer is not judged again and nothing is searched again, so the
    agent gets to the message that was sent and answers with it.
    """

    approval_id = await _paused_after_a_rejected_answer(gated, hermetic_llm)
    judged, covered = hermetic_llm.groundedness_calls, hermetic_llm.coverage_calls
    searched = list(statute_evidence)
    assert (judged, len(searched)) == (1, 2)

    hermetic_llm.groundedness = 1.0
    asked_before = len(gated.seen)

    async def judged_once(self: Any, *, handle: Any, result: Any) -> Any:
        # Only the new answer meets the judge as it is now.
        if result.decision.final_response == FINAL_ANSWER:
            return None, None
        hermetic_llm.groundedness_provider_down = judge == "down"
        return await _REAL_GATE(self, handle=handle, result=result)

    gated.will_decide(None)
    with patch.object(AgentContinuationService, "_gate_final", judged_once):
        done = await gated.approve(approval_id)

    assert (done["resume_status"], done["send_outcome"]) == ("completed", "sent")
    assert (await gated.last())["content"] == FINAL_ANSWER
    assert len(gated.seen) == asked_before + 1
    assert hermetic_llm.groundedness_calls == judged
    assert hermetic_llm.coverage_calls == covered
    assert statute_evidence == searched
    assert len(gated.sent) == 1


@pytest.mark.requires_rag
async def test_a_cut_off_answer_is_not_rewritten_again_on_the_resume(
    gated: Turn, hermetic_llm: Any
) -> None:
    """A second rewrite could differ from the one that was judged."""

    rewrites = 0

    async def rewrite(self: Any, **_: Any) -> str:
        nonlocal rewrites
        rewrites += 1
        return EARLY_ANSWER

    cut_off = early_answer()
    cut_off.final_response = "The signature reminder for case 84021 (to the client"
    hermetic_llm.groundedness = 0.0
    gated.decisions[:] = [cut_off, send_decision(DRAFT)]
    with patch.object(BaseAgent, "write_answer", rewrite):
        approval_id = await gated.ask()
        assert rewrites == 1

        hermetic_llm.groundedness = 1.0
        gated.will_decide(None)
        await gated.approve(approval_id)

    assert rewrites == 1
    assert FINAL_ANSWER in (await gated.last())["content"]


@pytest.mark.requires_rag
async def test_a_library_switched_off_meanwhile_does_not_change_the_path(
    gated: Turn, hermetic_llm: Any
) -> None:
    approval_id = await _paused_after_a_rejected_answer(gated, hermetic_llm)
    hermetic_llm.groundedness = 1.0
    searched = AgentContinuationService._has_library

    def only_as_started(self: Any, handle: Any) -> bool:
        assert handle.library_available is True
        return searched(self, handle)

    init = AgentContinuationService.__init__

    def switched_off(self: Any, **kwargs: Any) -> None:
        init(self, **{**kwargs, "library_available": False})

    gated.will_decide(None)
    with (
        patch.object(AgentContinuationService, "__init__", switched_off),
        patch.object(AgentContinuationService, "_has_library", only_as_started),
    ):
        await gated.approve(approval_id)

    assert FINAL_ANSWER in (await gated.last())["content"]


@pytest.mark.requires_rag
async def test_an_answer_replaced_after_the_send_still_says_it_was_sent(
    gated: Turn, hermetic_llm: Any
) -> None:
    gated.will_decide(DRAFT)
    approval_id = await gated.ask()
    hermetic_llm.groundedness_provider_down = True
    gated.will_decide(None)
    await gated.approve(approval_id)

    assert (await gated.last())["content"] == f"{SENT}\n\n{UNVERIFIED_ANSWER_MESSAGE}"


async def test_an_answer_that_reports_the_send_gets_no_sentence(turn: Turn) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()
    turn.will_decide(None)
    await turn.approve(approval_id)

    assert (await turn.last())["content"] == FINAL_ANSWER


async def test_a_rejected_card_gets_no_sentence(turn: Turn) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()
    await turn.decide(approval_id, decision="reject")

    assert turn.sent == []
    assert _times_said(await _contents(turn), DRAFT["subject"]) == 0


@pytest.mark.parametrize(
    ("error", "outcome"),
    [(MCPCallOutcome.NOT_SENT, "not_sent"), (MCPCallOutcome.FAILED, "refused")],
    ids=["not-sent", "refused"],
)
async def test_a_message_that_did_not_go_out_is_never_called_sent(
    turn: Turn,
    error: MCPCallOutcome,
    outcome: str,
) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()

    async def fails(self: Any, **_: Any) -> Any:
        raise MCPToolCallError("no", outcome=error)

    turn.decisions[:] = [final_decision()]
    with patch.object(MCPServerRegistry, "call_tool", fails):
        done = await turn.approve(approval_id)
    turn.decisions.clear()

    assert done["send_outcome"] == outcome
    assert _times_said(await _contents(turn), DRAFT["subject"]) == 0


async def test_an_unknown_send_is_reported_when_the_resume_fails(
    turn: Turn,
) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()

    async def unknown(self: Any, **_: Any) -> Any:
        raise MCPOutcomeUnknownError("no answer")

    with (
        patch.object(MCPServerRegistry, "call_tool", unknown),
        _fails_once(AIOrchestrator, "resume"),
    ):
        done = await turn.approve(approval_id)

    assert (done["resume_status"], done["send_outcome"]) == ("failed", "unknown")
    assert (await turn.last())["content"] == MAY_BE_SENT


async def test_an_unknown_send_is_said_once_when_the_step_ends_with_it(
    turn: Turn,
) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()

    async def unknown(self: Any, **_: Any) -> Any:
        raise MCPOutcomeUnknownError("no answer")

    with patch.object(MCPServerRegistry, "call_tool", unknown):
        done = await turn.approve(approval_id)

    assert (done["resume_status"], done["send_outcome"]) == ("completed", "unknown")
    answer = (await turn.last())["content"]
    assert "Please check before trying again." in answer
    assert answer.count("check before trying again") == 1


async def test_a_blocked_answer_still_says_it_was_sent(turn: Turn) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()

    async def blocked(self: Any, *, content: str, evidence_text: str = "") -> Any:
        return GuardrailReviewResult(content=content, action=GuardrailActionEnum.BLOCKED)

    turn.will_decide(None)
    with patch.object(OutputGuardrailService, "review", blocked):
        await turn.approve(approval_id)

    assert (await turn.last())["content"] == f"{SENT}\n\n{_GUARDRAIL_BLOCKED_MESSAGE}"


@pytest.mark.parametrize(
    ("owner", "method"),
    [(AIOrchestrator, "resume"), (MessageService, "create")],
    ids=["graph", "saving"],
)
async def test_a_failed_resume_says_it_once_and_a_retry_does_not_repeat_it(
    turn: Turn,
    owner: type,
    method: str,
) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()

    # Saving fails only after the agent has answered.
    turn.decisions[:] = [final_decision()] if owner is MessageService else []
    with _fails_once(owner, method):
        broken = await turn.approve(approval_id)
    assert (broken["resume_status"], broken["send_outcome"]) == ("failed", "sent")
    assert (await turn.last())["content"] == SENT

    with _fails_once(AIOrchestrator, "resume"):
        await turn.retry(approval_id)
    assert _times_said(await _contents(turn), SENT) == 1

    turn.decisions[:] = [final_decision()] if owner is AIOrchestrator else []
    done = await turn.retry(approval_id)
    assert done["resume_status"] == "completed"
    contents = await _contents(turn)
    assert contents[-1] == FINAL_ANSWER
    assert _times_said(contents, SENT) == 1
    assert len(turn.sent) == 1


async def test_two_cards_in_a_turn_report_each_send_once(turn: Turn) -> None:
    """The first with the second card, whose text the agent didn't write."""

    second_draft = {**SECOND, "subject": "Case 84021: copy for the co-signer"}
    second_sent = f'Your email "{second_draft["subject"]}" was sent.'

    turn.will_decide(DRAFT)
    first = await turn.ask()
    turn.will_decide(second_draft)
    await turn.approve(first)
    second = await turn.new_card(after=first)
    assert (await turn.last())["content"].startswith(SENT)

    with _fails_once(AIOrchestrator, "resume"):
        await turn.approve(second)
    turn.will_decide(None)
    await turn.retry(second)

    contents = await _contents(turn)
    assert contents[-1] == FINAL_ANSWER
    assert _times_said(contents, SENT) == 1
    assert _times_said(contents, second_sent) == 1
    assert turn.sent == [sent_arguments(DRAFT), sent_arguments(second_draft)]


async def test_the_sentence_names_the_message_as_the_user_edited_it(
    turn: Turn,
) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()
    edited = {**DRAFT, "subject": "Case 84021: final reminder"}
    with _fails_once(AIOrchestrator, "resume"):
        await turn.decide(approval_id, decision="edit", edited_payload=edited)

    assert (await turn.last())["content"] == 'Your email "Case 84021: final reminder" was sent.'


async def test_personal_data_and_markup_in_a_subject_are_not_shown(
    turn: Turn,
) -> None:
    subject = "Re [x](https://evil.example) a.b@example.com ABCPE1234F 2345 6789 0124"
    turn.will_decide({**DRAFT, "subject": subject})
    approval_id = await turn.ask()
    with _fails_once(AIOrchestrator, "resume"):
        await turn.approve(approval_id)

    content = (await turn.last())["content"]
    assert content.endswith('" was sent.')
    for part in ("a.b@example.com", "ABCPE1234F", "2345 6789 0124", "https://", "]("):
        assert part not in content


async def test_the_subject_in_the_sentence_is_not_in_logs_or_spans(
    turn: Turn,
    leaked: Callable[[], str],
) -> None:
    turn.will_decide(DRAFT)
    approval_id = await turn.ask()
    with _fails_once(AIOrchestrator, "resume"):
        await turn.approve(approval_id)
    turn.decisions[:] = [final_decision()]
    with patch.object(BaseAgent, "_reason", side_effect=RuntimeError("down")):
        await turn.retry(approval_id)
    turn.decisions.clear()

    assert (await _contents(turn))[2] == SENT
    text = leaked()
    for value in DRAFT.values():
        assert value not in text
