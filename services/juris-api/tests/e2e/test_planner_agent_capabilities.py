"""
E2E: the planner is told each agent's tools as the access policy
(packages/authz) grants them to the user.

Before, the planner's agent list was hand-written prose in planning.md,
disconnected from the policies the runtime enforces, so it could plan
steps no agent was allowed to carry out.

What's real: HTTP, JWT auth, Postgres (the user's role), the policy, the
planner's AgentCapabilityCatalog and prompt builder, the execution graph, the
answer-quality gate.

What's mocked: LLMClient.generate_structured() -- the planner's call
(recorded, answered with a fixed one-step plan) and the agent's call (a
FINAL answer). MCPServerRegistry.is_available(), for the half with a gateway:
this app runs without one. Retrieval finds nothing (empty_corpus); the answer content
isn't what this test checks.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from adapters.clients.llm.base import LLMClient
from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision
from core.enums import AgentTypeEnum, ExecutionModeEnum, IntentEnum
from core.models.planning import ExecutionPlanResponseSchema, ExecutionStepResponseSchema
from tests.e2e.hitl_helpers import legal_agent_may_send
from wiring.factories.access_policy import get_policy_engine

QUESTION = "What does section 66 of the IT Act 2000 say about computer related offences?"


async def _planner_prompt(e2e_client, registered_user, conversation_id) -> str:
    planner_prompts: list[str] = []

    async def fake_generate_structured(self, *, request, response_model):
        if response_model is ExecutionPlanResponseSchema:
            planner_prompts.append("\n\n".join(m.content for m in request.messages))
            return ExecutionPlanResponseSchema(
                intent=IntentEnum.LEGAL_RESEARCH,
                mode=ExecutionModeEnum.SEQUENTIAL,
                steps=(
                    ExecutionStepResponseSchema(
                        id="step-1", agent=AgentTypeEnum.LEGAL, instruction=QUESTION
                    ),
                ),
            )
        return AgentDecision(decision_type=AgentDecisionType.FINAL, final_response="Answer.")

    with patch.object(LLMClient, "generate_structured", fake_generate_structured):
        response = await e2e_client.post(
            "/api/v1/chat",
            data={"conversation_id": conversation_id, "message": QUESTION},
            headers=registered_user["headers"],
        )

    assert response.status_code == 200, response.text
    (prompt,) = planner_prompts
    return prompt


def _agent_section(prompt: str, agent: str) -> str:
    start = prompt.index(f"### `{agent}`")
    end = prompt.find("\n### ", start + 1)
    return prompt[start : end if end != -1 else None]


async def _legal_tools(e2e_client, user, conversation_id) -> set[str]:
    section = _agent_section(await _planner_prompt(e2e_client, user, conversation_id), "legal")
    return {tool for tool in get_policy_engine().policy.tools if f"`{tool}`" in section}


@pytest.mark.requires_rag
@pytest.mark.asyncio
async def test_the_planner_prompt_follows_the_flags_and_the_users_role(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    empty_corpus: list[str],
    hermetic_llm,
) -> None:
    messaging = {"email_send", "slack_post"}
    off = await _legal_tools(e2e_client, registered_user, conversation_id)
    assert {"retriever", "case_law_search"} <= off
    assert not off & messaging

    # Allowed, but nothing could send it: without the gateway there is no route.
    async with legal_agent_may_send():
        assert await _legal_tools(e2e_client, registered_user, conversation_id) == off

    # The next plan sees a changed flag, and a changed role.
    routes = patch.object(MCPServerRegistry, "is_available", lambda self, *, server_name: True)
    async with legal_agent_may_send():
        with routes:
            on = await _legal_tools(e2e_client, registered_user, conversation_id)
            assert on == off | messaging

            async with session_factory() as session:
                await session.execute(
                    update(User).where(User.id == registered_user["user_id"]).values(role="reader")
                )
                await session.commit()
            reader = await _legal_tools(e2e_client, registered_user, conversation_id)
            assert reader == off
