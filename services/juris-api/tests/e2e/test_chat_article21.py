"""
POST /api/v1/chat with "what is article 21 in india?".

The LLM is faked (planner + agent). Retrieval, auth, persistence and
the lifecycle are real. The turn must finish with the scripted answer
stored on the conversation, not the generic execution-failed string.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from httpx import AsyncClient

from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.base import BaseAgent
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from agentic.planning.llm_planner import LLMPlanGenerator
from core.dto.planning import ExecutionPlanDTO, ExecutionStepDTO
from core.enums import AgentTypeEnum, ExecutionModeEnum, IntentEnum, MessageRoleEnum

ARTICLE_21 = "what is article 21 in india?"
ANSWER = (
    "Article 21 of the Constitution of India protects life and personal "
    "liberty, and it cannot be taken away except according to procedure "
    "established by law."
)
GENERIC_FAILURE = "I wasn't able to complete this request"


def _plan() -> ExecutionPlanDTO:
    return ExecutionPlanDTO(
        intent=IntentEnum.LEGAL_RESEARCH,
        mode=ExecutionModeEnum.SEQUENTIAL,
        steps=(
            ExecutionStepDTO(
                id="step-1",
                agent=AgentTypeEnum.LEGAL,
                instruction=ARTICLE_21,
                depends_on=(),
                stage=1,
                arguments={},
            ),
        ),
        metadata={},
    )


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_chat_article_21_persists_the_answer(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    hermetic_llm,
) -> None:
    decision = AgentDecision(
        decision_type=AgentDecisionType.FINAL,
        final_response=ANSWER,
    )

    async def fake_reason(self, *, request, context=()):
        return decision

    async def fake_plan(self, *, request):
        return _plan()

    with (
        patch.object(LLMPlanGenerator, "generate", fake_plan),
        patch.object(BaseAgent, "_reason", fake_reason),
    ):
        response = await e2e_client.post(
            "/api/v1/chat",
            data={"conversation_id": conversation_id, "message": ARTICLE_21},
            headers=registered_user["headers"],
        )

    assert response.status_code == 200, response.text
    body = response.json()
    content = body["data"]["response"]["content"]
    assert content == ANSWER
    assert GENERIC_FAILURE not in content
    assert statute_evidence == [ARTICLE_21]
    assert hermetic_llm.groundedness_calls == 1

    async with session_factory() as session:
        events = await MessageRepository(session=session).list(
            conversation_id=conversation_id,
        )

    roles = [event.role for event in events]
    assert roles == [MessageRoleEnum.USER, MessageRoleEnum.ASSISTANT]
    assert events[0].content == ARTICLE_21
    assert events[1].content == ANSWER


GENERAL_KNOWLEDGE = (
    "Article 21 of the Constitution of India says no person shall be deprived "
    "of life or personal liberty except according to procedure established by law."
)


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_chat_article_21_off_corpus_answers_as_labeled_general_knowledge(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    statute_evidence: list[str],
    hermetic_llm,
) -> None:
    """
    The retriever returns an IT Act chunk (the Article 21 miss the corpus
    really has) and the coverage judge says it doesn't address the
    question. The agent reasons once (with a "library has nothing" note,
    not evidence) and answers; the gate labels it as general knowledge
    instead of running a corrective retrieval: answer_basis
    general_knowledge, and no label sentence in the content (clients show
    one). Faked: planner, coverage
    verdict, the agent's decision; real: retrieval tool, lifecycle,
    relevance scoring, persistence.
    """

    from agentic.agents.runtime.continuation import GENERAL_KNOWLEDGE_LABEL, LIBRARY_DISABLED_LABEL

    hermetic_llm.coverage = False
    reason_contexts: list[tuple] = []

    async def fake_reason(self, *, request, context=()):
        reason_contexts.append(tuple(context))
        return AgentDecision(
            decision_type=AgentDecisionType.FINAL,
            final_response=GENERAL_KNOWLEDGE,
        )

    async def fake_plan(self, *, request):
        return _plan()

    with (
        patch.object(LLMPlanGenerator, "generate", fake_plan),
        patch.object(BaseAgent, "_reason", fake_reason),
    ):
        response = await e2e_client.post(
            "/api/v1/chat",
            data={"conversation_id": conversation_id, "message": ARTICLE_21},
            headers=registered_user["headers"],
        )

    assert response.status_code == 200, response.text
    body = response.json()["data"]
    content = body["response"]["content"]
    assert content == GENERAL_KNOWLEDGE
    for label in (GENERAL_KNOWLEDGE_LABEL, LIBRARY_DISABLED_LABEL):
        assert label not in content
    assert body["response"]["citations"] == []
    assert body["assistant_message"]["answer_basis"] == "general_knowledge"
    assert GENERIC_FAILURE not in content
    assert len(reason_contexts) == 1
    # The IT Act chunk never reached the model as evidence.
    assert all(item.source_name == "runtime_feedback" for item in reason_contexts[0])
    assert statute_evidence == [ARTICLE_21]  # only the seed searched
    assert hermetic_llm.coverage_calls == 1
    assert hermetic_llm.groundedness_calls == 0

    async with session_factory() as session:
        events = await MessageRepository(session=session).list(
            conversation_id=conversation_id,
        )

    assistant = events[1]
    assert assistant.content == content
    assert assistant.message_metadata["answer_basis"] == "general_knowledge"
    assert assistant.message_metadata["answered"] is True
    assert assistant.message_metadata["termination_reason"] == "completed"

    listed = await e2e_client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=registered_user["headers"],
    )
    assert listed.status_code == 200, listed.text
    by_id = {item["id"]: item for item in listed.json()["data"]["items"]}
    assert by_id[assistant.id]["answer_basis"] == "general_knowledge"
    assert by_id[assistant.id]["content"] == GENERAL_KNOWLEDGE
    assert by_id[assistant.id]["metadata"]["answer_basis"] == "general_knowledge"
