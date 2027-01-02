"""
E2E: the signed-in user and the acting agent are known wherever an MCP tool runs.

The MCP gateway client signs each call for the two it finds in
core/request_context.py and refuses a call without them, so
every path that can run a tool is covered: one
called inside the graph (on /chat, and on /chat/stream, whose pump is a
background task), an approved send after the interrupt, and a retried resume.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import AsyncClient

from adapters.clients.mcp.registry import MCPServerRegistry
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision, AgentToolCall
from agentic.tools.search_engine.case_law_search import CaseLawSearchTool
from application.services.hitl_resume import HitlResumeService
from core.dto.clients.mcp import MCPToolCallResult
from core.request_context import current_acting_agent, current_request_context
from tests.e2e.hitl_helpers import (
    CHAT_MESSAGE,
    approve_then_final_script,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
)

# (tool name, user and agent when it was called)
SeenCalls = list[tuple[str, str | None, str | None]]


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> SeenCalls:
    calls: SeenCalls = []

    async def call_tool(self, *, server_name, tool_name, arguments, approval_id=None, sender=None):
        context = current_request_context()
        calls.append((tool_name, context.user_id if context else None, current_acting_agent()))
        return MCPToolCallResult(
            tool_name=tool_name,
            server_name=server_name,
            is_error=False,
            content=[{"type": "text", "text": "ok"}],
        )

    monkeypatch.setattr(MCPServerRegistry, "call_tool", call_tool)
    return calls


@pytest_asyncio.fixture
async def may_send() -> AsyncIterator[None]:
    async with legal_agent_may_send():
        yield


async def _chat(client: AsyncClient, path: str, user: dict, conversation_id: str) -> dict[str, Any]:
    """One turn on either route; returns the assistant message's metadata."""

    response = await client.post(
        f"/api/v1/{path}",
        data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
        headers=user["headers"],
    )
    assert response.status_code == 200, response.text

    if path == "chat":
        metadata = response.json()["data"]["assistant_message"]["metadata"]
    else:
        events = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        metadata = events[-1]["metadata"]
    assert isinstance(metadata, dict)
    return metadata


@pytest.mark.parametrize("path", ["chat", "chat/stream"])
@pytest.mark.asyncio
async def test_tool_called_inside_the_graph(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    monkeypatch: pytest.MonkeyPatch,
    seen: SeenCalls,
    path: str,
) -> None:
    async def search(self: CaseLawSearchTool, **_: Any) -> str:
        context = current_request_context()
        seen.append(("search", context.user_id if context else None, current_acting_agent()))
        return "Nothing found."

    monkeypatch.setattr(CaseLawSearchTool, "execute", search)
    look_it_up = AgentDecision(
        decision_type=AgentDecisionType.TOOL_CALL,
        reason="Look for earlier cases.",
        tool_call=AgentToolCall(tool_name="case_law_search", parameters={"query": "case 84021"}),
    )
    with scripted_boundaries([look_it_up, final_decision()], None):
        await _chat(e2e_client, path, registered_user, conversation_id)

    assert seen == [("search", registered_user["user_id"], "legal")]


@pytest.mark.parametrize("path", ["chat", "chat/stream"])
@pytest.mark.asyncio
async def test_approved_send_after_the_interrupt(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    seen: SeenCalls,
    path: str,
) -> None:
    with scripted_boundaries(approve_then_final_script(), None):
        metadata = await _chat(e2e_client, path, registered_user, conversation_id)
        assert seen == []
        approved = await e2e_client.post(
            f"/api/v1/approvals/{metadata['approval']['approval_id']}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )

    assert approved.json()["data"]["resume_status"] == "completed", approved.text
    assert seen == [("send_message", registered_user["user_id"], "legal")]


@pytest.mark.asyncio
async def test_send_made_by_a_retried_resume(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    seen: SeenCalls,
) -> None:
    async def fails_before_sending(self, **kwargs):
        raise RuntimeError("stopped before the send")

    with scripted_boundaries(approve_then_final_script(), None):
        metadata = await _chat(e2e_client, "chat", registered_user, conversation_id)
        approval_url = f"/api/v1/approvals/{metadata['approval']['approval_id']}"

        with patch.object(HitlResumeService, "_approved_tool_result", fails_before_sending):
            first = await e2e_client.post(
                approval_url, json={"decision": "approve"}, headers=registered_user["headers"]
            )
        assert first.json()["data"]["resume_status"] == "failed", first.text
        assert seen == []

        retried = await e2e_client.post(
            f"{approval_url}/resume", headers=registered_user["headers"]
        )

    assert retried.json()["data"]["resume_status"] == "completed", retried.text
    assert seen == [("send_message", registered_user["user_id"], "legal")]
