"""
The general-knowledge gate for drafted documents (JA-125).

On a library miss a FINAL is accepted only if it cites nothing; a draft
numbers its own clauses and names statutes, so the plan's DRAFTING intent
(the step metadata's "intent") changes two things: clause/section numbers
are the document's own structure, and the statutes it names are checked
against the curated list instead. Every other mark of a cited source is
still rejected, and a non-drafting answer is gated exactly as before.

Golden cases with fixed model outputs, RAG off (the cloud deployment's
setting), through the real AgentExecution and AgentContinuationService.
"""

from __future__ import annotations

import dataclasses
import logging
from unittest.mock import AsyncMock

import pytest

from agentic.agents.runtime.continuation import (
    DRAFTING_NOTE,
    LIBRARY_DISABLED_NOTE,
    NO_SOURCES_ANSWER_MESSAGE,
)
from agentic.agents.runtime.execution import AgentExecution
from agentic.agents.runtime.lifecycle.termination import AgentExecutionStatus, TerminationReason
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.tools.result import ToolResult
from core.dto.agent import AgentRequestDTO
from core.enums import AnswerBasisEnum
from tests.unit.agentic.agents.runtime.test_library_unavailable import _continuation
from tests.unit.agentic.agents.runtime.test_no_evidence_and_lifecycle import (  # noqa: F401
    AGENT_ID,
    QUESTION,
    _evaluation,
    _gk_reply,
    _request,
    _search_result,
    execution,
    llm_client,
)
from tests.unit.agentic.agents.runtime.test_no_evidence_and_lifecycle import (
    _continuation as _rag_continuation,
)

RENT_DRAFT = """RENT AGREEMENT

This Rent Agreement is made at Ahmedabad, Gujarat on this [date] day of [month], [year].

1. PARTIES
1.1 [Name of Lessor], residing at [address] (the "Lessor").
1.2 [Name of Lessee], residing at [address] (the "Lessee").

2. PREMISES
The residential premises described in Schedule A (the "Premises").

3. TERM
3.1 Eleven months from [start date].
3.2 Renewable by mutual written consent; see Clause 7.

4. RENT AND DEPOSIT
4.1 Rent of Rs. [amount] per month, payable by the 5th of each month.
4.2 A refundable security deposit of Rs. [amount].

5. TERMINATION
Either party may end this tenancy by fifteen days' notice, as Section 106 of the
Transfer of Property Act, 1882 provides for a month-to-month tenancy.

6. REGISTRATION AND STAMP DUTY
This Agreement shall be stamped under the Gujarat Stamp Act, 1958 and, if
required, registered under the Registration Act, 1908. Rule 2 of the house
rules in Schedule B applies.

7. GOVERNING LAW
The laws of India; courts at Ahmedabad have jurisdiction.

SCHEDULE A: [description of the Premises]
SCHEDULE B: House rules.
"""

NDA_DRAFT = """MUTUAL NON-DISCLOSURE AGREEMENT

Between [Company A] Private Limited and [Company B] Private Limited.

1. Purpose. The parties will exchange Confidential Information to evaluate [purpose].
2. Confidential Information. 2.1 All non-public information disclosed in any form.
3. Obligations. Each party shall keep the other's Confidential Information secret.
4. Term. Three years from the Effective Date; obligations survive for two more.
5. Remedies. This Agreement is a contract under the Indian Contract Act, 1872, and
   either party may seek an injunction for a breach.
6. Disputes. Arbitration under the Arbitration and Conciliation Act, 1996, seated at [city].
"""

NOTICE_DRAFT = """LEGAL NOTICE

To: [Name of Tenant], [address]

1. My client, [Name of Landlord], let the premises at [address] to you at a monthly rent of Rs. [amount].
2. You have not paid rent for [months], totalling Rs. [amount].
3. Your tenancy is terminated with effect from [date], as permitted by the Transfer of Property Act.
4. You are called upon to pay the arrears and vacate within fifteen days of receiving this notice.
5. Failing this, my client will initiate proceedings at your cost.

[Advocate for the Landlord]
"""

INVENTED_DRAFT = RENT_DRAFT.replace(
    "registered under the Registration Act, 1908",
    "registered under the Rent Protection Act, 2011",
)


def _drafting_request() -> AgentRequestDTO:
    return dataclasses.replace(_request(), metadata={"intent": "drafting"})


async def _gate(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    answer: str,
    *,
    drafting: bool = True,
):
    continuation = _continuation(library_available=False)
    llm_client.generate_structured.return_value = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=answer,
    )
    request = _drafting_request() if drafting else _request()
    handle = await execution.start(agent_id=AGENT_ID, request=request)
    await continuation.seed_evidence(handle=handle)
    result = await continuation.execute(handle=handle, initial_result=await handle.reason())
    return handle, result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "draft",
    [RENT_DRAFT, NDA_DRAFT, NOTICE_DRAFT],
    ids=["rent_agreement_ahmedabad", "mutual_nda", "notice_unpaid_rent"],
)
async def test_a_drafted_document_passes_the_gate(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    draft: str,
) -> None:
    handle, result = await _gate(execution, llm_client, draft)

    assert handle.lifecycle.state.status is AgentExecutionStatus.COMPLETED
    assert handle.lifecycle.state.partial_response == draft.strip()
    # The answer_basis label stays: clients show it with the draft.
    assert result.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE


@pytest.mark.asyncio
async def test_an_invented_act_rejects_the_draft_and_the_log_names_it(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        handle, result = await _gate(execution, llm_client, INVENTED_DRAFT)

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE
    (record,) = (r for r in caplog.records if getattr(r, "statute", None))
    assert record.statute == "Rent Protection Act, 2011"
    assert record.reason == "unknown_statute"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mark",
    [
        "as held in the leading case [1]",
        "Sources: Transfer of Property Act commentary",
        "(see kchn_9f2a1c)",
        "according to the retrieved documents, eleven months is usual",
        "as the uploaded document requires",
        "[source 2]",
        "(relevance=0.91)",
    ],
)
async def test_a_draft_still_may_not_cite_a_source(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    mark: str,
) -> None:
    handle, result = await _gate(execution, llm_client, f"{RENT_DRAFT}\n8. NOTE\n{mark}.\n")

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
async def test_a_non_drafting_answer_citing_a_section_is_rejected_as_before(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    handle, result = await _gate(
        execution,
        llm_client,
        "Murder is punishable under Section 302 with death or life imprisonment.",
        drafting=False,
    )

    assert result.result.termination_reason == TerminationReason.NO_EVIDENCE.value
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
async def test_the_same_draft_without_the_drafting_intent_is_still_rejected(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    handle, _ = await _gate(execution, llm_client, RENT_DRAFT, drafting=False)

    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
async def test_a_drafting_miss_tells_the_model_how_to_draft(
    execution: AgentExecution,  # noqa: F811
) -> None:
    continuation = _continuation(library_available=False)
    handle = await execution.start(agent_id=AGENT_ID, request=_drafting_request())

    await continuation.seed_evidence(handle=handle)

    (note,) = (item.content for item in handle.reasoning_context)
    assert note == f"{LIBRARY_DISABLED_NOTE} {DRAFTING_NOTE}"


@pytest.mark.asyncio
async def test_a_section_outside_the_recorded_range_rejects_the_draft(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    draft = RENT_DRAFT.replace("Section 106 of the", "Section 206 of the")

    handle, _ = await _gate(execution, llm_client, draft)

    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


# The direct-draft path (drafts_directly / draft_document): a drafting step
# writes its document in one plain-text call, not inside the JSON decision
# (qwen3.8-27b on Groq closed final_response after ~140 tokens in the
# JA-125 eval), then goes through the same draft-aware gate.


async def _draft_directly(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    draft: str,
    *,
    request: AgentRequestDTO | None = None,
):
    continuation = _continuation(library_available=False)
    llm_client.generate.return_value = _gk_reply(draft)
    handle = await execution.start(agent_id=AGENT_ID, request=request or _drafting_request())
    return continuation, handle


@pytest.mark.asyncio
@pytest.mark.parametrize("draft", [RENT_DRAFT, NDA_DRAFT, NOTICE_DRAFT])
async def test_a_drafting_step_drafts_in_one_plain_text_call(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    draft: str,
) -> None:
    continuation, handle = await _draft_directly(execution, llm_client, draft)

    assert continuation.drafts_directly(handle)
    outcome = await continuation.draft_document(handle=handle)

    assert outcome.result.decision.final_response == draft.strip()
    assert outcome.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE
    llm_client.generate_structured.assert_not_awaited()
    (call,) = llm_client.generate.await_args_list
    system = call.kwargs["request"].messages[0].content
    assert "Draft the complete document" in system
    assert "blanks in square brackets" in system


@pytest.mark.asyncio
async def test_a_directly_drafted_invented_act_gets_the_no_sources_reply(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    continuation, handle = await _draft_directly(execution, llm_client, INVENTED_DRAFT)

    outcome = await continuation.draft_document(handle=handle)

    assert outcome.result.termination_reason == TerminationReason.NO_EVIDENCE
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE


@pytest.mark.asyncio
async def test_other_steps_and_drafts_with_uploads_use_the_decision_loop(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    continuation, plain = await _draft_directly(
        execution, llm_client, RENT_DRAFT, request=_request()
    )
    with_upload = _drafting_request()
    with_upload = dataclasses.replace(
        with_upload,
        context=dataclasses.replace(with_upload.context, uploaded_files=("lease.pdf",)),
    )
    _, uploaded = await _draft_directly(execution, llm_client, RENT_DRAFT, request=with_upload)

    assert not continuation.drafts_directly(plain)
    assert not continuation.drafts_directly(uploaded)


# Statute retry: a draft the statute check rejects is drafted once more,
# told which statute (and its listed title and year); only a second
# rejection gives the no-sources reply. Both attempts are logged.

WRONG_YEAR_DRAFT = RENT_DRAFT.replace(
    "Transfer of Property Act, 1882", "Transfer of Property Act, 1872"
)


def _call_messages(client: AsyncMock, index: int) -> list[tuple[str, str]]:
    request = client.generate.await_args_list[index].kwargs["request"]
    return [(message.role.value, message.content) for message in request.messages]


@pytest.mark.asyncio
async def test_a_wrong_year_is_corrected_on_the_retry_and_the_draft_passes(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    continuation, handle = await _draft_directly(execution, llm_client, WRONG_YEAR_DRAFT)
    llm_client.generate.side_effect = [_gk_reply(WRONG_YEAR_DRAFT), _gk_reply(RENT_DRAFT)]

    with caplog.at_level(logging.INFO, logger="agentic.agents.runtime.continuation"):
        outcome = await continuation.draft_document(handle=handle)

    assert outcome.result.decision.final_response == RENT_DRAFT.strip()
    assert outcome.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE
    assert llm_client.generate.await_count == 2

    first, second = _call_messages(llm_client, 0), _call_messages(llm_client, 1)
    assert "statute_check" not in " ".join(content for _, content in first)
    system = second[0]
    assert system[0] == "system" and "could not be confirmed" in system[1]
    assert "Transfer of Property Act, 1872" not in system[1]  # model output stays out of SYSTEM
    (check,) = (
        content for role, content in second if role == "user" and "<statute_check>" in content
    )
    assert 'named "Transfer of Property Act, 1872"' in check
    assert "on record as: Transfer of Property Act, 1882" in check

    rejected = [r for r in caplog.records if r.message.startswith("Drafted document rejected")]
    assert [(r.attempt, r.reason, r.statute) for r in rejected] == [
        (1, "year_mismatch", "Transfer of Property Act, 1872")
    ]
    retries = [r for r in caplog.records if getattr(r, "operation", "") == "draft_statute_retry"]
    assert [(r.attempt, getattr(r, "accepted", None)) for r in retries] == [(1, None), (2, True)]


@pytest.mark.asyncio
async def test_an_invented_act_is_still_rejected_after_the_retry(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    continuation, handle = await _draft_directly(execution, llm_client, INVENTED_DRAFT)

    with caplog.at_level(logging.INFO, logger="agentic.agents.runtime.continuation"):
        outcome = await continuation.draft_document(handle=handle)

    assert outcome.result.termination_reason == TerminationReason.NO_EVIDENCE
    assert handle.lifecycle.state.partial_response == NO_SOURCES_ANSWER_MESSAGE
    assert llm_client.generate.await_count == 2
    (check,) = (
        content
        for role, content in _call_messages(llm_client, 1)
        if role == "user" and "<statute_check>" in content
    )
    assert 'named "Rent Protection Act, 2011"' in check
    assert "No Act by that name and year could be confirmed" in check

    rejected = [r for r in caplog.records if r.message.startswith("Drafted document rejected")]
    assert [(r.attempt, r.reason) for r in rejected] == [
        (1, "unknown_statute"),
        (2, "unknown_statute"),
    ]
    retries = [r for r in caplog.records if getattr(r, "operation", "") == "draft_statute_retry"]
    assert [(r.attempt, getattr(r, "accepted", None)) for r in retries] == [(1, None), (2, False)]


@pytest.mark.asyncio
async def test_a_cited_source_is_not_retried(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    continuation, handle = await _draft_directly(
        execution, llm_client, f"{RENT_DRAFT}\nSources: [1]"
    )

    outcome = await continuation.draft_document(handle=handle)

    assert outcome.result.termination_reason == TerminationReason.NO_EVIDENCE
    assert llm_client.generate.await_count == 1


# Retrieval stays for drafts when the library is on: the passages go to
# the draft call and become the answer's sources.


@pytest.mark.asyncio
async def test_with_the_library_on_a_draft_is_given_the_retrieved_passages(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    passage = "106. Duration of certain leases in absence of written contract or local usage."
    continuation = _rag_continuation(
        tool_results=[_search_result(passage)], evaluation=_evaluation(relevance=0.9)
    )
    llm_client.generate.return_value = _gk_reply(RENT_DRAFT)
    handle = await execution.start(agent_id=AGENT_ID, request=_drafting_request())

    assert continuation.drafts_directly(handle)
    outcome = await continuation.draft_document(handle=handle)

    continuation._tool_execution_service.execute.assert_awaited_once()
    assert outcome.result.decision.final_response == RENT_DRAFT.strip()
    assert outcome.evaluation_summary.answer_basis is AnswerBasisEnum.LIBRARY
    messages = _call_messages(llm_client, 0)
    assert messages[0][0] == "system" and "Library passages are given" in messages[0][1]
    assert passage not in messages[0][1]
    (block,) = (c for r, c in messages if r == "user" and "<retrieved_context>" in c)
    assert passage in block
    assert messages[-1] == ("user", QUESTION)
    assert any(item.content == passage for item in handle.reasoning_context)


@pytest.mark.asyncio
async def test_with_the_library_on_a_miss_drafts_from_general_knowledge(
    execution: AgentExecution,  # noqa: F811
    llm_client: AsyncMock,  # noqa: F811
) -> None:
    nothing = ToolResult(tool_name="retriever", success=True, content="", evidence=(), error=None)
    continuation = _rag_continuation(tool_results=[nothing], evaluation=_evaluation(relevance=0.9))
    llm_client.generate.return_value = _gk_reply(RENT_DRAFT)
    handle = await execution.start(agent_id=AGENT_ID, request=_drafting_request())

    outcome = await continuation.draft_document(handle=handle)

    continuation._tool_execution_service.execute.assert_awaited_once()
    assert outcome.evaluation_summary.answer_basis is AnswerBasisEnum.GENERAL_KNOWLEDGE
    assert not any("<retrieved_context>" in c for _, c in _call_messages(llm_client, 0))
