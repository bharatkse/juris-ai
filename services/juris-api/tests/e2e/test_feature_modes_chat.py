"""
Runtime settings end to end: modes switched through the admin API on the
running app, no restart, against real Postgres.

Faked (LLMs only): the planner's provider calls (LocalLLMClient /
OpenAICompatibleClient .generate, recorded per provider) and the agent's decision
(BaseAgent._reason). Real: the app's lifespan, RuntimeSettingsService,
the admin API (validation, versions, audit), tool registry, seed
retrieval guard, lifecycle, answer gate, persistence.

Every test leaves system_settings and its audit as it found them (autouse).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
import pytest_asyncio
from httpx import AsyncClient
from juris_rag import HybridRetriever
from sqlalchemy import delete, select, text

import main
from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.openai_compatible import OpenAICompatibleClient
from adapters.persistence.sqlalchemy.models.system_setting import SystemSetting, SystemSettingAudit
from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory
from agentic.agents.base import BaseAgent
from agentic.agents.runtime.continuation import GENERAL_KNOWLEDGE_LABEL, LIBRARY_DISABLED_LABEL
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from config.settings import get_settings
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO
from core.enums import MessageRoleEnum
from core.models.planning import ExecutionPlanResponseSchema

# The real LLMClient.generate, before hermetic_llm replaces it.
REAL_GENERATE = LLMClient.generate

ARTICLE_21 = "what is article 21 in india?"
ANSWER = (
    "Article 21 of the Constitution of India says no person shall be deprived "
    "of life or personal liberty except according to procedure established by law."
)
GENERIC_FAILURE = "I wasn't able to complete this request"
SETTINGS = "/api/v1/admin/settings"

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
    local_models: list[str] = field(default_factory=list)
    groq: list[str] = field(default_factory=list)
    retrieval: list[str] = field(default_factory=list)
    reason: int = 0


@pytest_asyncio.fixture(autouse=True)
async def restore_settings_table() -> AsyncIterator[None]:
    """
    Leave system_settings and its audit exactly as they were: rows this test
    added are deleted, keys that existed get their value back. Never touches
    anything else (the tests may run against a shared dev database).
    """

    # Pooled connections may belong to a previous test's event loop
    # (e2e_client does the same before it starts the app).
    await dispose_engine()
    async with session_factory() as session:
        before = {
            row.key: (row.value, row.version)
            for row in (await session.execute(select(SystemSetting))).scalars()
        }
        audit_before = set((await session.execute(select(SystemSettingAudit.id))).scalars())
    yield
    async with session_factory() as session:
        for row in (await session.execute(select(SystemSetting))).scalars():
            if row.key not in before:
                await session.delete(row)
            else:
                row.value, row.version = before[row.key]
        await session.execute(
            delete(SystemSettingAudit).where(SystemSettingAudit.id.not_in(audit_before))
        )
        await session.commit()
    runtime = getattr(main.app.state, "runtime_settings", None)
    if runtime is not None:
        runtime.invalidate()


async def _promote(user: dict, role: str) -> dict:
    async with session_factory() as session:
        await session.execute(
            text("update users set role = :role where id = :id"),
            {"role": role, "id": user["user_id"]},
        )
        await session.commit()
    return user


@pytest_asyncio.fixture
async def admin_user(second_registered_user: dict) -> dict:
    return await _promote(second_registered_user, "admin")


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded = Calls()

    async def local_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        recorded.local.append(request.messages[-1].content[:80])
        recorded.local_models.append(self.model)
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
    monkeypatch.setattr(OpenAICompatibleClient, "generate", groq_generate)
    monkeypatch.setattr(HybridRetriever, "retrieve", retrieve)
    monkeypatch.setattr(BaseAgent, "_reason", fake_reason)
    return recorded


async def _set(client: AsyncClient, admin: dict, key: str, value: object) -> dict:
    current = (await client.get(f"{SETTINGS}/{key}", headers=admin["headers"])).json()["data"]
    response = await client.patch(
        f"{SETTINGS}/{key}",
        json={"value": value, "version": current["version"]},
        headers=admin["headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _chat(client: AsyncClient, user: dict, conversation_id: str):
    return await client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": ARTICLE_21},
        headers=user["headers"],
    )


async def _capabilities(client: AsyncClient, user: dict) -> dict:
    return (await client.get("/api/v1/capabilities", headers=user["headers"])).json()["data"]


async def _assistant(conversation_id: str):
    async with session_factory() as session:
        events = await MessageRepository(session=session).list(conversation_id=conversation_id)
    assert [event.role for event in events] == [MessageRoleEnum.USER, MessageRoleEnum.ASSISTANT]
    return events[1]


# --- RAG switched without a restart ---------------------------------------------


@pytest.mark.asyncio
async def test_rag_off_via_the_admin_api_makes_no_rag_calls(
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    await _set(e2e_client, admin_user, "rag.enabled", False)

    caps = await _capabilities(e2e_client, registered_user)
    response = await _chat(e2e_client, registered_user, conversation_id)

    assert caps["rag"] == "disabled"
    assert caps["memory"] is False
    assert response.status_code == 200, response.text
    content = response.json()["data"]["response"]["content"]
    assert LIBRARY_DISABLED_LABEL not in content
    assert response.json()["data"]["assistant_message"]["answer_basis"] == "general_knowledge"
    assert response.json()["data"]["response"]["citations"] == []
    assert calls.retrieval == []
    assert calls.groq == []
    assistant = await _assistant(conversation_id)
    assert assistant.message_metadata["answer_basis"] == "general_knowledge"
    assert assistant.message_metadata["termination_reason"] == "completed"
    assert assistant.message_metadata["answered"] is True


@pytest.mark.asyncio
@pytest.mark.requires_rag
async def test_rag_back_on_retrieves_again_on_the_next_turn(
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
) -> None:
    await _set(e2e_client, admin_user, "rag.enabled", False)
    off_conversation = (
        await e2e_client.post("/api/v1/conversations", json={}, headers=registered_user["headers"])
    ).json()["data"]["id"]
    await _chat(e2e_client, registered_user, off_conversation)
    assert calls.retrieval == []

    await _set(e2e_client, admin_user, "rag.enabled", True)
    on_conversation = (
        await e2e_client.post("/api/v1/conversations", json={}, headers=registered_user["headers"])
    ).json()["data"]["id"]
    response = await _chat(e2e_client, registered_user, on_conversation)

    assert response.status_code == 200, response.text
    assert calls.retrieval == [ARTICLE_21]  # the seed retrieval is back
    data = response.json()["data"]
    assert GENERAL_KNOWLEDGE_LABEL not in data["response"]["content"]
    assert data["assistant_message"]["answer_basis"] == "general_knowledge"
    assert (await _capabilities(e2e_client, registered_user))["rag"] == "enabled"


@pytest.mark.asyncio
@pytest.mark.requires_rag
async def test_a_mid_turn_change_does_not_affect_the_turn_in_flight(
    calls: Calls,
    monkeypatch: pytest.MonkeyPatch,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    async def reason_then_switch_rag_off(self, *, request, context=()):
        calls.reason += 1
        await _set(e2e_client, admin_user, "rag.enabled", False)
        return AgentDecision(decision_type=AgentDecisionType.FINAL, final_response=ANSWER)

    monkeypatch.setattr(BaseAgent, "_reason", reason_then_switch_rag_off)

    response = await _chat(e2e_client, registered_user, conversation_id)

    # The turn kept the snapshot it started with (RAG on): the seed
    # retrieval ran, so it is a library miss answered from general knowledge.
    assert response.status_code == 200, response.text
    assert calls.retrieval == [ARTICLE_21]
    data = response.json()["data"]
    assert data["assistant_message"]["answer_basis"] == "general_knowledge"
    assert GENERAL_KNOWLEDGE_LABEL not in data["response"]["content"]
    # The next turn sees the change.
    assert (await _capabilities(e2e_client, registered_user))["rag"] == "disabled"


@pytest.mark.asyncio
async def test_with_rag_off_the_planner_prompt_has_no_retriever(
    monkeypatch: pytest.MonkeyPatch,
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    prompts: list[str] = []

    async def local_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        prompts.append("\n".join(message.content for message in request.messages))
        return LLMResponseDTO(content=PLAN_JSON, provider="local", model=self.model)

    monkeypatch.setattr(LocalLLMClient, "generate", local_generate)
    await _set(e2e_client, admin_user, "rag.enabled", False)

    await _chat(e2e_client, registered_user, conversation_id)

    assert prompts
    assert "`retriever`" not in prompts[0]
    assert "`legal`" in prompts[0]


@pytest.mark.asyncio
async def test_with_rag_off_turning_memory_on_is_a_typed_409(
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
) -> None:
    await _set(e2e_client, admin_user, "rag.enabled", False)

    response = await e2e_client.put(
        "/api/v1/memory/settings", json={"enabled": True}, headers=registered_user["headers"]
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RAG_DISABLED"
    assert "isn't enabled in this deployment" in response.json()["error"]["message"]


@pytest.mark.asyncio
async def test_with_rag_off_the_stream_ends_with_the_labeled_answer(
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    await _set(e2e_client, admin_user, "rag.enabled", False)

    async with e2e_client.stream(
        "POST",
        "/api/v1/chat/stream",
        data={"conversation_id": conversation_id, "message": ARTICLE_21},
        headers=registered_user["headers"],
    ) as response:
        assert response.status_code == 200
        raw = (await response.aread()).decode("utf-8")

    events = [
        json.loads(line[len("data:") :]) for line in raw.splitlines() if line.startswith("data:")
    ]
    # Progress events (phase, elapsed_ms) carry no text.
    events = [event for event in events if "phase" not in event]
    streamed = "".join(event["content"] for event in events)
    assert "event: error" not in raw
    assert LIBRARY_DISABLED_LABEL not in streamed
    assert ANSWER in streamed
    complete = events[-1]
    assert complete["is_final"] is True
    assert complete["metadata"]["response_metadata"]["answer_basis"] == "general_knowledge"
    assert calls.retrieval == []
    assert (await _assistant(conversation_id)).content == streamed


@pytest.mark.asyncio
async def test_with_rag_off_an_upload_is_still_read_and_answered_from(
    monkeypatch: pytest.MonkeyPatch,
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    """
    Uploads are parsed directly (ParserTool), not through RAG, so they keep
    working with RAG off; the answer built from the file is accepted as
    tool_evidence without evidence scoring (skipped by design).
    """

    clause = "Either party may terminate this lease on 30 days' written notice."
    prompts: list[str] = []

    async def reason_from_upload(self, *, request, context=()):
        prompts.append("\n".join(item.content for item in context))
        return AgentDecision(
            decision_type=AgentDecisionType.FINAL,
            final_response="The lease can be ended on 30 days' written notice.",
        )

    monkeypatch.setattr(BaseAgent, "_reason", reason_from_upload)
    await _set(e2e_client, admin_user, "rag.enabled", False)

    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": "How much notice ends the lease?"},
        files={"files": ("lease.txt", clause.encode(), "text/plain")},
        headers=registered_user["headers"],
    )

    assert response.status_code == 200, response.text
    assert clause in prompts[0]
    assert (
        response.json()["data"]["response"]["content"]
        == "The lease can be ended on 30 days' written notice."
    )
    assert calls.retrieval == []
    assistant = await _assistant(conversation_id)
    assert assistant.message_metadata["answer_basis"] == "tool_evidence"


# --- Local routing switched without a restart -------------------------------------


@pytest.mark.asyncio
async def test_local_routing_plans_on_ollama_only_and_a_model_change_applies(
    calls: Calls,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    # Set here, not taken from the environment: CI has no LLM_LOCAL_BASE_URL,
    # and routing.provider=local is rejected without one. Never contacted
    # (`calls` stubs the local client).
    await _set(e2e_client, admin_user, "llm.local.base_url", "http://127.0.0.1:9")
    await _set(e2e_client, admin_user, "routing.provider", "local")
    await _set(e2e_client, admin_user, "llm.local.model", "qwen3:4b")

    response = await _chat(e2e_client, registered_user, conversation_id)

    assert response.status_code == 200, response.text
    assert len(calls.local) == 1
    assert calls.local_models == ["qwen3:4b"]
    assert calls.groq == []
    assert (await _capabilities(e2e_client, registered_user))["routing_provider"] == "local"


@pytest.mark.asyncio
async def test_local_routing_with_a_wrong_ollama_url_is_a_typed_error(
    monkeypatch: pytest.MonkeyPatch,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
    conversation_id: str,
) -> None:
    groq: list[str] = []

    async def groq_generate(self: LLMClient, *, request: LLMRequestDTO) -> LLMResponseDTO:
        groq.append("called")
        raise AssertionError("no silent fallback to Groq")

    # The real local call, to a port nothing listens on.
    monkeypatch.setattr(LocalLLMClient, "generate", REAL_GENERATE)
    monkeypatch.setattr(OpenAICompatibleClient, "generate", groq_generate)
    # The URL first: routing.provider=local is rejected without one, and CI
    # has no LLM_LOCAL_BASE_URL in its environment.
    await _set(e2e_client, admin_user, "llm.local.base_url", "http://127.0.0.1:9")
    await _set(e2e_client, admin_user, "routing.provider", "local")

    response = await _chat(e2e_client, registered_user, conversation_id)

    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "PLANNING_LOCAL_MODEL_UNAVAILABLE"
    assert response.headers["Retry-After"]
    assert groq == []


# --- Admin API: authorization, conflicts, audit --------------------------------------


@pytest.mark.asyncio
async def test_only_admins_can_use_the_settings_api_while_settings_are_closed(
    monkeypatch: pytest.MonkeyPatch,
    e2e_client: AsyncClient,
    registered_user: dict,
    admin_user: dict,
) -> None:
    monkeypatch.setattr(get_settings().security, "SETTINGS_OPEN_TO_ALL_USERS", False)
    reader = await _promote(registered_user, "reader")
    calls = [
        ("GET", SETTINGS, None),
        ("GET", f"{SETTINGS}/rag.enabled", None),
        ("PATCH", f"{SETTINGS}/rag.enabled", {"value": False, "version": 0}),
        ("DELETE", f"{SETTINGS}/rag.enabled?version=0", None),
        ("POST", f"{SETTINGS}/test-local-llm", {}),
    ]

    for method, url, body in calls:
        anonymous = await e2e_client.request(method, url, json=body)
        denied = await e2e_client.request(method, url, json=body, headers=reader["headers"])
        assert anonymous.status_code == 401, (method, url)
        assert denied.status_code == 403, (method, url)

    listed = await e2e_client.get(SETTINGS, headers=admin_user["headers"])
    assert listed.status_code == 200
    keys = {item["key"] for item in listed.json()["data"]}
    assert {"rag.enabled", "routing.provider", "llm.local.base_url", "planner.timeout_s"} <= keys
    caps = await _capabilities(e2e_client, admin_user)
    assert caps["can_manage_settings"] is True
    assert (await _capabilities(e2e_client, reader))["can_manage_settings"] is False


@pytest.mark.asyncio
async def test_open_settings_let_any_signed_in_user_use_the_settings_api(
    monkeypatch: pytest.MonkeyPatch,
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    # SETTINGS_OPEN_TO_ALL_USERS (temporary, on by default): a user whose
    # role lacks manage_settings still passes, and /capabilities says so.
    monkeypatch.setattr(get_settings().security, "SETTINGS_OPEN_TO_ALL_USERS", True)
    reader = await _promote(registered_user, "reader")

    for url in (SETTINGS, f"{SETTINGS}/rag.enabled", "/api/v1/admin/usage/users"):
        response = await e2e_client.get(url, headers=reader["headers"])
        assert response.status_code == 200, (url, response.text)
        assert (await e2e_client.get(url)).status_code == 401, url
    assert (await _capabilities(e2e_client, reader))["can_manage_settings"] is True


@pytest.mark.asyncio
async def test_concurrent_writes_one_wins_the_other_is_409(
    e2e_client: AsyncClient,
    admin_user: dict,
) -> None:
    async def write(value: float):
        return await e2e_client.patch(
            f"{SETTINGS}/planner.timeout_s",
            json={"value": value, "version": 0},
            headers=admin_user["headers"],
        )

    first, second = await asyncio.gather(write(30), write(60))

    assert sorted([first.status_code, second.status_code]) == [200, 409]
    loser = first if first.status_code == 409 else second
    assert loser.json()["error"]["code"] == "SETTINGS_VERSION_CONFLICT"


@pytest.mark.asyncio
async def test_writes_are_validated_audited_and_resettable(
    e2e_client: AsyncClient,
    admin_user: dict,
) -> None:
    invalid = await e2e_client.patch(
        f"{SETTINGS}/routing.local_fallback_to_remote",
        json={"value": True, "version": 0},
        headers=admin_user["headers"],
    )
    unknown = await e2e_client.patch(
        f"{SETTINGS}/rag.everything",
        json={"value": True, "version": 0},
        headers=admin_user["headers"],
    )
    changed = await _set(e2e_client, admin_user, "rag.min_rerank_score", 0.2)
    reset = await e2e_client.delete(
        f"{SETTINGS}/rag.min_rerank_score?version={changed['version']}",
        headers=admin_user["headers"],
    )

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "SETTINGS_INVALID_VALUE"
    assert unknown.status_code == 404
    assert (changed["value"], changed["source"], changed["version"]) == (0.2, "db", 1)
    assert reset.status_code == 200
    assert reset.json()["data"]["source"] != "db"

    async with session_factory() as session:
        audit = (
            (
                await session.execute(
                    select(SystemSettingAudit)
                    .where(SystemSettingAudit.changed_by == admin_user["user_id"])
                    .order_by(SystemSettingAudit.changed_at)
                )
            )
            .scalars()
            .all()
        )
    assert [(row.key, row.old_value, row.new_value, row.changed_by) for row in audit] == [
        ("rag.min_rerank_score", None, 0.2, admin_user["user_id"]),
        ("rag.min_rerank_score", 0.2, None, admin_user["user_id"]),
    ]
    assert all(row.request_id for row in audit)
