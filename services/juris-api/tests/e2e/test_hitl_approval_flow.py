"""
E2E: the HITL send flow, over real HTTP, real Postgres, real Redis.

auth -> chat asks to email the client -> the agent proposes an
email_send draft -> the turn pauses and tells the user it needs their
approval -> POST /approvals/{id} (approve / edit / reject) -> the
approved (or edited) draft is sent exactly once, or nothing is sent ->
the conversation shows the outcome.

What's real: routing, JWT auth, RBAC (the default "member" role),
Postgres (users, conversations, agent_actions,
approvals), the Postgres LangGraph checkpointer, the execution graph,
ToolExecutionService, the real EmailSendTool and its
ApprovalRecordVerifier, ApprovalLifecycleService and HitlResumeService.
What's patched (LLM calls, answer judge, the Gmail MCP hop): see
tests/e2e/hitl_helpers.py.

Before the S4 fix an "approved send" ran the email tool's read path (a
mail search) and nothing was sent; before A5 the RBAC stub refused
every real user, so this test had to patch RBAC out.

Requires the real Postgres/Redis docker compose services running
(`./setup.sh --install --dependency postgres
--dependency redis`). Run via `make test-e2e`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import update

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.repositories.message import (
    MessageRepository,
)
from adapters.persistence.sqlalchemy.session import session_factory
from application.services.message import MessageService
from config.settings import get_settings
from core.enums import ApprovalStatusEnum
from tests.e2e.hitl_helpers import (
    DRAFT,
    FINAL_ANSWER,
    approve_then_final_script,
    legal_agent_may_send,
    scripted_boundaries,
    sent_arguments,
    start_pending_send,
)
from wiring.factories.access_policy import get_policy_engine

# tests/conftest.py's pytest_collection_modifyitems auto-tags every
# test under tests/e2e/ with the "e2e" marker — no pytestmark needed
# here, matching the existing unit/smoke convention.


@pytest_asyncio.fixture
async def legal_agent_send_policy() -> AsyncIterator[None]:
    async with legal_agent_may_send():
        yield


async def _resumed_events(conversation_id: str) -> list:
    # Reads the rows HitlResumeService just wrote. Fetching them over
    # HTTP is covered by test_conversation_messages.py.
    async with session_factory() as session:
        events = await MessageService(
            session=session,
            repository=MessageRepository(session=session),
        ).list(conversation_id=conversation_id, limit=20)

    return [
        event for event in events if (event.message_metadata or {}).get("resumed_agent_action_id")
    ]


@pytest.mark.asyncio
async def test_approved_draft_is_sent_exactly_once(
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
    conversation_id: str,
    legal_agent_send_policy: None,
) -> None:
    mcp_calls: list[dict[str, Any]] = []

    with scripted_boundaries(approve_then_final_script(), mcp_calls):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        assert approval["status"] == ApprovalStatusEnum.WAITING.value
        approval_id = approval["approval_id"]

        # Nothing is sent before a human decides.
        assert mcp_calls == []

        # Another user can't decide it -- approve, reject or edit -- and
        # nothing is sent.
        for other_decision in (
            {"decision": "approve"},
            {"decision": "reject"},
            {"decision": "edit", "edited_payload": {"to": "attacker@example.org"}},
        ):
            forbidden = await e2e_client.post(
                f"/api/v1/approvals/{approval_id}",
                json=other_decision,
                headers=second_registered_user["headers"],
            )
            assert forbidden.status_code == 403, forbidden.text
        assert mcp_calls == []

        approve = await e2e_client.post(
            f"/api/v1/approvals/{approval_id}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )
        assert approve.status_code == 200, approve.text
        body = approve.json()["data"]
        assert body["status"] == ApprovalStatusEnum.APPROVED.value
        assert body["resume_status"] == "completed"

    # Sent, exactly once, exactly as proposed -- despite the replayed
    # reasoning call on resume.
    assert mcp_calls == [
        {"server_name": "gmail", "tool_name": "send_message", "arguments": sent_arguments(DRAFT)}
    ]

    resumed = await _resumed_events(conversation_id)
    assert len(resumed) == 1
    assert resumed[0].content == FINAL_ANSWER


@pytest.mark.asyncio
async def test_edited_draft_is_sent_as_edited(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    legal_agent_send_policy: None,
) -> None:
    """
    An EDIT used to leave the conversation paused for good (NOT_RESUMED).
    """

    mcp_calls: list[dict[str, Any]] = []
    edited_body = "Please sign the agreement by Friday."

    with scripted_boundaries(approve_then_final_script(), mcp_calls):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )

        edit = await e2e_client.post(
            f"/api/v1/approvals/{approval['approval_id']}",
            json={"decision": "edit", "edited_payload": {"body": edited_body}},
            headers=registered_user["headers"],
        )
        assert edit.status_code == 200, edit.text
        assert edit.json()["data"]["status"] == ApprovalStatusEnum.EDITED.value
        assert edit.json()["data"]["resume_status"] == "completed"

    assert mcp_calls == [
        {
            "server_name": "gmail",
            "tool_name": "send_message",
            "arguments": sent_arguments({**DRAFT, "body": edited_body}),
        }
    ]
    assert len(await _resumed_events(conversation_id)) == 1


@pytest.mark.asyncio
async def test_rejected_draft_is_never_sent(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    legal_agent_send_policy: None,
) -> None:
    mcp_calls: list[dict[str, Any]] = []

    # On reject the replayed send decision gets the rejection back and the
    # turn ends without FINAL, so only two reasoning calls happen.
    with scripted_boundaries(approve_then_final_script()[:1], mcp_calls):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )

        reject = await e2e_client.post(
            f"/api/v1/approvals/{approval['approval_id']}",
            json={"decision": "reject"},
            headers=registered_user["headers"],
        )
        assert reject.status_code == 200, reject.text
        assert reject.json()["data"]["resume_status"] == "completed"

    assert mcp_calls == []

    resumed = await _resumed_events(conversation_id)
    assert len(resumed) == 1
    assert "not approved" in resumed[0].content


@pytest.mark.parametrize("revoked", ["role", "agent_permission", "messaging_flag"])
@pytest.mark.asyncio
async def test_a_permission_removed_before_the_decision_stops_the_approved_send(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    legal_agent_send_policy: None,
    monkeypatch: pytest.MonkeyPatch,
    revoked: str,
) -> None:
    """The approval is for the message; it doesn't replace the permission."""

    mcp_calls: list[dict[str, Any]] = []
    decisions = approve_then_final_script()

    with scripted_boundaries(decisions, mcp_calls):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_url = f"/api/v1/approvals/{approval['approval_id']}"

        if revoked == "role":
            async with session_factory() as session:
                await session.execute(
                    update(User).where(User.id == registered_user["user_id"]).values(role="reader")
                )
                await session.commit()
        elif revoked == "messaging_flag":
            monkeypatch.setattr(get_settings().agent_policy, "ENABLE_MESSAGING_TOOLS", False)
        else:
            _legal_agent_loses("email_send", monkeypatch)

        approved = await e2e_client.post(
            approval_url, json={"decision": "approve"}, headers=registered_user["headers"]
        )
        body = approved.json()["data"]
        assert (body["resume_status"], body["send_outcome"]) == ("completed", "refused"), body
        assert body["can_retry"] is False

        # Nor later, once the permission is back.
        monkeypatch.undo()
        again = await e2e_client.post(f"{approval_url}/resume", headers=registered_user["headers"])
        assert again.status_code == 409, again.text

    assert mcp_calls == []
    (answer,) = await _resumed_events(conversation_id)
    assert answer.content == FINAL_ANSWER
    assert decisions == []


def _legal_agent_loses(tool: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """As after a deploy with a policy.yaml that no longer grants it."""

    policy = get_policy_engine().policy
    rules = tuple(
        rule.model_copy(update={"tools": tuple(t for t in rule.tools if t != tool)})
        if "legal" in rule.agents
        else rule
        for rule in policy.rules
    )
    monkeypatch.setattr(get_policy_engine(), "policy", policy.model_copy(update={"rules": rules}))
