"""
POST /api/v1/chat "what is article 21 in india?" under each debug-flag
combination (config/debug.py): defaults, RAG_ENABLED=false only,
ROUTING_LLM_PROVIDER=local only, and both.

Faked (LLMs only): the planner's provider calls (LocalLLMClient /
GroqClient .generate, recorded per provider) and the agent's decision
(BaseAgent._reason). Real: the app's lifespan and wiring under the
flags, the planner (LLMPlanGenerator, its prompt and parsing), tool
registry, seed retrieval, lifecycle, answer gate, persistence.

These are the debug mode's own tests: never quarantine them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from httpx import AsyncClient

import main
from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.persistence.sqlalchemy.repositories.conversation_event import (
    ConversationEventRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.base import BaseAgent
from agentic.agents.runtime.continuation import GENERAL_KNOWLEDGE_LABEL, LIBRARY_DISABLED_LABEL
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO
from core.enums import MessageRoleEnum
from core.models.planning import ExecutionPlanResponseSchema
from rag.disabled import DisabledEmbeddingProvider
from rag.hybrid_retriever import HybridRetriever

ARTICLE_21 = "what is article 21 in india?"
ANSWER = (
    "Article 21 of the Constitution of India says no person shall be deprived "
    "of life or personal liberty except according to procedure established by law."
)
GENERIC_FAILURE = "I wasn't able to complete this request"

PLAN_JSON = ExecutionPlanResponseSchema.model_validate(
    {
        "intent": "legal_research",
        "mode": "sequential",
        "steps": [
            {
                "id": "step-1",
                "agent": "legal",
                "instruction": ARTICLE_21,
                "depends_on": [],
                "stage": 1,
                "arguments": {},
            }
        ],
        "metadata": {},
    }
).model_dump_json()


@dataclass
class Calls:
    local: list[str] = field(default_factory=list)
    groq: list[str] = field(default_factory=list)
    retrieval: list[str] = field(default_factory=list)
    reason: int = 0


@dataclass(frozen=True)
class Mode:
    rag_enabled: bool
    routing: str


MODES = {
    "defaults": Mode(rag_enabled=True, routing="default"),
    "rag_disabled": Mode(rag_enabled=False, routing="default"),
    "local_routing": Mode(rag_enabled=True, routing="local"),
    "both": Mode(rag_enabled=False, routing="local"),
}


@pytest.fixture(params=list(MODES), ids=list(MODES))
def debug_mode(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Mode:
    """Set the flags before the app starts (request it ahead of e2e_client)."""

    mode = MODES[request.param]
    # main.settings is get_settings()'s cached instance, which wiring reads.
    monkeypatch.setattr(main.settings.debug, "RAG_ENABLED", mode.rag_enabled)
    monkeypatch.setattr(main.settings.debug, "ROUTING_LLM_PROVIDER", mode.routing)
    return mode


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded = Calls()

    async def local_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        recorded.local.append(request.messages[-1].content[:80])
        return LLMResponseDTO(content=PLAN_JSON, provider="local", model=self.model)

    async def groq_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        recorded.groq.append(request.messages[-1].content[:80])
        raise AssertionError("no Groq call is expected on the planning path")

    async def retrieve(self, *, query: str, top_k: int = 5, **_kwargs):
        recorded.retrieval.append(query)
        return []

    async def fake_reason(self, *, request, context=()):
        recorded.reason += 1
        return AgentDecision(decision_type=AgentDecisionType.FINAL, final_response=ANSWER)

    monkeypatch.setattr(LocalLLMClient, "generate", local_generate)
    monkeypatch.setattr(GroqClient, "generate", groq_generate)
    monkeypatch.setattr(HybridRetriever, "retrieve", retrieve)
    monkeypatch.setattr(BaseAgent, "_reason", fake_reason)
    return recorded


@pytest.mark.asyncio
async def test_article_21_answers_in_every_debug_mode(
    debug_mode: Mode,
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
) -> None:
    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": ARTICLE_21},
        headers=registered_user["headers"],
    )

    assert response.status_code == 200, response.text
    content = response.json()["data"]["response"]["content"]
    # RAG off: the library wasn't searched, so the label says search is
    # disabled rather than "not found".
    label = GENERAL_KNOWLEDGE_LABEL if debug_mode.rag_enabled else LIBRARY_DISABLED_LABEL
    assert content.startswith(label)
    assert ANSWER in content
    assert GENERIC_FAILURE not in content

    # Planning ran on the local model in every mode; never on Groq.
    assert len(calls.local) == 1
    assert calls.groq == []
    assert calls.reason == 1

    embedding_disabled = isinstance(main.app.state.embedding_provider, DisabledEmbeddingProvider)
    if debug_mode.rag_enabled:
        assert calls.retrieval == [ARTICLE_21]  # the seed retrieval
        assert not embedding_disabled
    else:
        assert calls.retrieval == []  # nothing in the request path searched
        assert embedding_disabled

    async with session_factory() as session:
        events = await ConversationEventRepository(session=session).list(
            conversation_id=conversation_id,
        )

    assert [event.role for event in events] == [MessageRoleEnum.USER, MessageRoleEnum.ASSISTANT]
    assistant = events[1]
    assert assistant.content == content
    assert assistant.event_metadata["answered"] is True
    assert assistant.event_metadata["termination_reason"] == "completed"
    assert assistant.event_metadata["answer_basis"] == "general_knowledge"


@pytest.fixture
def local_routing_down(monkeypatch: pytest.MonkeyPatch) -> Calls:
    """Local routing, and the local model unreachable."""

    from core.exceptions.client import ClientConnectionError

    monkeypatch.setattr(main.settings.debug, "ROUTING_LLM_PROVIDER", "local")
    recorded = Calls()

    async def local_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        recorded.local.append("down")
        raise ClientConnectionError()

    async def groq_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        recorded.groq.append(request.messages[-1].content[:80])
        raise AssertionError("no silent fallback to Groq")

    monkeypatch.setattr(LocalLLMClient, "generate", local_generate)
    monkeypatch.setattr(GroqClient, "generate", groq_generate)
    return recorded


@pytest.mark.asyncio
async def test_local_routing_down_is_a_typed_error_without_fallback(
    local_routing_down: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
) -> None:
    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": ARTICLE_21},
        headers=registered_user["headers"],
    )

    assert response.status_code == 503, response.text
    error = response.json()["error"]
    assert error["code"] == "PLANNING_LOCAL_MODEL_UNAVAILABLE"
    assert "local routing model is unavailable" in error["message"]
    assert response.headers["Retry-After"]
    assert local_routing_down.local == ["down"]
    assert local_routing_down.groq == []
