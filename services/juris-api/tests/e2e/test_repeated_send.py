"""
E2E: an agent that proposes, within one turn, a message this turn already
sent gets told so instead of a second approval card. Everything else it may
want to send is still proposed.

The restart between the send and the resume: test_approval_processes.py.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.agents.base import BaseAgent
from agentic.agents.runtime.continuation import ALREADY_SENT_NOTE
from agentic.decisions.schemas import AgentDecision
from application.services.sent_calls import SentCallsReader
from core.dto.clients.mcp import MCPCallOutcome
from core.exceptions.mcp import MCPToolCallError
from tests.e2e.hitl_helpers import (
    DRAFTS,
    FINAL_ANSWER,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    send_decision,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import fetch_action

OTHER = {
    "email_send": [{"to": "other@example.org"}, {"body": "Please sign it today."}],
    "slack_post": [{"channel": "#case-90210"}, {"text": "Please sign it today."}],
}
MCP_TOOLS = {"email_send": "send_message", "slack_post": "chat_postMessage"}


@pytest.fixture(params=["email_send", "slack_post"])
def tool(request: pytest.FixtureRequest) -> str:
    return str(request.param)


class Turn:
    """One user's conversation, with the agent's decisions scripted."""

    def __init__(self, client: AsyncClient, user: dict, conversation_id: str, tool: str) -> None:
        self._client = client
        self._user = user
        self._conversation_id = conversation_id
        self.tool = tool
        self.draft = dict(DRAFTS[tool])
        self.sent: list[dict[str, Any]] = []
        self.told: list[str] = []
        self.decisions: list[AgentDecision] = []

    def send(self, **changes: str) -> AgentDecision:
        return send_decision({**self.draft, **changes}, tool_name=self.tool)

    async def ask(self) -> str:
        approval = await start_pending_send(
            self._client, user=self._user, conversation_id=self._conversation_id
        )
        return str(approval["approval_id"])

    async def decide(self, approval_id: str, decision: str = "approve", **body: Any) -> str | None:
        """Decide it, and return the id of the card the agent put up next."""

        response = await self._client.post(
            f"/api/v1/approvals/{approval_id}",
            json={"decision": decision, **body},
            headers=self._user["headers"],
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["resume_status"] == "completed"
        assert self.decisions == [], "the agent was asked less often than scripted"

        messages = await self._client.get(
            f"/api/v1/conversations/{self._conversation_id}/messages",
            headers=self._user["headers"],
        )
        last = messages.json()["data"]["items"][-1]
        approval = last["metadata"].get("approval")
        if approval is None:
            return None
        assert approval["status"] == "waiting"
        return str(approval["approval_id"])

    async def last_message(self) -> str:
        messages = await self._client.get(
            f"/api/v1/conversations/{self._conversation_id}/messages",
            headers=self._user["headers"],
        )
        return str(messages.json()["data"]["items"][-1]["content"])

    async def stored_sends(self, approval_id: str) -> list[list[str]]:
        thread_id = (await fetch_action(approval_id)).thread_id
        return await SentCallsReader(session_factory=session_factory)(
            thread_id=thread_id, user_id=self._user["user_id"]
        )


@pytest.fixture
async def turn(e2e_client: AsyncClient, registered_user: dict, conversation_id: str, tool: str):
    turn = Turn(e2e_client, registered_user, conversation_id, tool)
    async with legal_agent_may_send(tool):
        with scripted_boundaries(turn.decisions, turn.sent):
            scripted_reason = BaseAgent._reason

            async def reason(self: BaseAgent, *, request: Any, context: Any = ()) -> AgentDecision:
                turn.told.extend(
                    item.content for item in context if item.content == ALREADY_SENT_NOTE
                )
                return await scripted_reason(self, request=request, context=context)

            with patch.object(BaseAgent, "_reason", reason):
                yield turn


async def test_an_identical_repeat_gets_no_second_card(turn: Turn) -> None:
    turn.decisions.append(turn.send())
    approval_id = await turn.ask()

    # The replayed proposal; then the repeat, its arguments in another order.
    repeat = send_decision(dict(reversed(turn.draft.items())), tool_name=turn.tool)
    turn.decisions.extend([turn.send(), repeat, final_decision()])

    assert await turn.decide(approval_id) is None
    assert await turn.last_message() == FINAL_ANSWER
    assert turn.told, "the agent was not told that it was sent"
    assert [(call["tool_name"], call["arguments"]) for call in turn.sent] == [
        (MCP_TOOLS[turn.tool], turn.draft)
    ]


async def test_neither_the_original_draft_nor_the_edited_one_is_proposed_again(
    turn: Turn,
) -> None:
    edit = OTHER[turn.tool][1]
    turn.decisions.append(turn.send())
    approval_id = await turn.ask()

    turn.decisions.extend([turn.send(), turn.send(), turn.send(**edit), final_decision()])

    assert await turn.decide(approval_id, "edit", edited_payload=edit) is None
    assert await turn.last_message() == FINAL_ANSWER
    assert [call["arguments"] for call in turn.sent] == [{**turn.draft, **edit}]


@pytest.mark.parametrize("changed", [0, 1], ids=["recipient", "content"])
async def test_another_recipient_or_content_is_still_proposed(turn: Turn, changed: int) -> None:
    other = OTHER[turn.tool][changed]
    turn.decisions.append(turn.send())
    first = await turn.ask()

    turn.decisions.extend([turn.send(), turn.send(**other)])
    second = await turn.decide(first)
    assert second is not None

    # Replayed: both proposals. Then repeats of both, neither proposed.
    turn.decisions.extend(
        [turn.send(), turn.send(**other), turn.send(), turn.send(**other), final_decision()]
    )
    assert await turn.decide(second) is None
    assert [call["arguments"] for call in turn.sent] == [turn.draft, {**turn.draft, **other}]


async def test_the_same_message_in_a_new_request_is_proposed(turn: Turn) -> None:
    for _ in range(2):
        turn.decisions.append(turn.send())
        approval_id = await turn.ask()
        turn.decisions.extend([turn.send(), final_decision()])
        assert await turn.decide(approval_id) is None

    assert [call["arguments"] for call in turn.sent] == [turn.draft, turn.draft]


async def test_a_refused_send_can_be_proposed_again(turn: Turn) -> None:
    scripted_call_tool = MCPServerRegistry.call_tool
    refusals = [MCPToolCallError("no such method", outcome=MCPCallOutcome.FAILED)]

    async def refuse_once(self: MCPServerRegistry, **kwargs: Any) -> Any:
        if refusals:
            raise refusals.pop()
        return await scripted_call_tool(self, **kwargs)

    turn.decisions.append(turn.send())
    first = await turn.ask()

    with patch.object(MCPServerRegistry, "call_tool", refuse_once):
        turn.decisions.extend([turn.send(), turn.send()])
        second = await turn.decide(first)
        assert second is not None
        assert await turn.stored_sends(first) == []

        turn.decisions.extend([turn.send(), turn.send(), final_decision()])
        assert await turn.decide(second) is None

    assert len(turn.sent) == 1


async def test_a_rejected_send_can_be_proposed_again(turn: Turn) -> None:
    """
    The runtime ends the agent's step after a rejection, so the next proposal
    comes with a new request, or from another step of the plan: for those, the
    turn's stored actions must not count the rejected message as sent.
    """

    turn.decisions.append(turn.send())
    first = await turn.ask()
    turn.decisions.append(turn.send())
    assert await turn.decide(first, "reject") is None
    assert await turn.stored_sends(first) == []

    turn.decisions.append(turn.send())
    second = await turn.ask()
    turn.decisions.extend([turn.send(), final_decision()])
    assert await turn.decide(second) is None

    assert len(turn.sent) == 1
