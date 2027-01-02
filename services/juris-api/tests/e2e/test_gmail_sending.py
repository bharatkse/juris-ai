"""
E2E: an email from the user's own Gmail, over the API's own routes: connecting,
Google's question, and every way it can end. The gateway runs as its own process
with the fake Google behind it (gmail_stack.py).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response

from config.mcp_gateway import MCPGatewaySettings
from core.enums import AgentActionStatusEnum
from main import app
from tests.e2e.deletion_helpers import delete_conversation
from tests.e2e.gmail_stack import CONNECTION, SENDER, GmailStack, running_gmail_stack
from tests.e2e.hitl_helpers import (
    DRAFT,
    FINAL_ANSWER,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    send_decision,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import fetch_action
from tests.e2e.test_mcp_gateway import _answers, audit_env, audit_server

__all__ = ["audit_env", "audit_server"]

pytestmark = pytest.mark.asyncio

EMAIL = {**DRAFT, "to": [DRAFT["to"]]}


@pytest_asyncio.fixture
async def gmail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    audit_env: dict[str, str],  # noqa: F811
) -> AsyncIterator[GmailStack]:
    async with running_gmail_stack(
        tmp_path=tmp_path, monkeypatch=monkeypatch, audit_env=audit_env
    ) as stack:
        yield stack


class Chat:
    """One user, their conversation and the card in it."""

    def __init__(self, client: AsyncClient, user: dict, conversation_id: str) -> None:
        self.client, self.user, self.conversation_id = client, user, conversation_id
        self.approval_id = ""

    async def propose(self) -> None:
        approval = await start_pending_send(
            self.client, user=self.user, conversation_id=self.conversation_id
        )
        self.approval_id = approval["approval_id"]

    async def request(self, method: str, path: str = "", **kwargs: Any) -> Response:
        return await self.client.request(
            method,
            f"/api/v1/approvals/{self.approval_id}{path}",
            headers=self.user["headers"],
            **kwargs,
        )

    async def draft(self) -> dict[str, Any]:
        response = await self.request("GET", "/draft")
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()["data"]
        return found

    async def approve(self, **edit: Any) -> dict[str, Any]:
        response = await self.request(
            "POST",
            json={
                "decision": "edit" if edit else "approve",
                "draft_fingerprint": (await self.draft())["fingerprint"],
                **({"edited_payload": edit} if edit else {}),
            },
        )
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()["data"]
        return found

    async def answer(self, allow: bool) -> Response:
        return await self.request("POST", "/confirmation", json={"allow": allow})

    async def check_again(self) -> Response:
        return await self.request("POST", "/resume")

    async def card(self) -> dict[str, Any]:
        response = await self.client.get(
            f"/api/v1/conversations/{self.conversation_id}/messages", headers=self.user["headers"]
        )
        (approval,) = (
            message["metadata"]["approval"]
            for message in response.json()["data"]["items"]
            if message["metadata"].get("approval")
        )
        return dict(approval)


@pytest_asyncio.fixture
async def chat(
    gmail: GmailStack, e2e_client: AsyncClient, registered_user: dict, conversation_id: str
) -> AsyncIterator[Chat]:
    """A connected user with a proposed email."""

    decisions = [send_decision(), final_decision()]
    async with legal_agent_may_send():
        with scripted_boundaries(decisions, None):
            found = Chat(e2e_client, registered_user, conversation_id)
            await gmail.connect(e2e_client, registered_user)
            await found.propose()
            yield found


def _code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


# --- Connecting ---------------------------------------------------------------


async def test_connecting_and_disconnecting(
    gmail: GmailStack, e2e_client: AsyncClient, registered_user: dict, second_registered_user: dict
) -> None:
    async def shown(user: dict) -> Any:
        response = await e2e_client.get(CONNECTION, headers=user["headers"])
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["data"]["available"] is True
        return response.json()["data"].get("connection")

    assert await shown(registered_user) is None
    signed_in = await gmail.sign_in(e2e_client, registered_user)

    # Another browser's, or a made-up, proof connects nothing and nobody.
    other = await gmail.sign_in(e2e_client, second_registered_user)
    for flow in (other["flow"], "made-up", registered_user["headers"]["Authorization"].split()[1]):
        mixed = await gmail.finish(e2e_client, {**signed_in, "flow": flow})
        assert mixed.json()["data"] == {"result": "expired"}
    assert await shown(registered_user) is None
    assert await shown(second_registered_user) is None

    await gmail.connect(e2e_client, registered_user)
    connection = await shown(registered_user)
    assert (connection["active"], connection["address"]) == (True, SENDER)
    assert set(connection) == {"active", "address", "connected_at"}
    assert await shown(second_registered_user) is None
    every = await e2e_client.get("/api/v1/connections", headers=registered_user["headers"])
    assert every.headers["cache-control"] == "no-store"
    assert every.json()["data"] == {
        "integrations": [{"integration": "gmail", "available": True, "connection": connection}]
    }
    unknown = await e2e_client.post(
        "/api/v1/connections/google-drive/start", headers=registered_user["headers"]
    )
    assert _code(unknown) == (404, "INTEGRATION_NOT_AVAILABLE")

    again = await e2e_client.post(f"{CONNECTION}/start", headers=registered_user["headers"])
    assert _code(again) == (409, "ALREADY_CONNECTED")

    gone = await e2e_client.delete(CONNECTION, headers=registered_user["headers"])
    assert gone.json()["data"] == {"revoked": True}
    assert await shown(registered_user) is None


async def test_without_the_gateway_nothing_is_claimed_about_gmail(
    gmail: GmailStack, e2e_client: AsyncClient, registered_user: dict
) -> None:
    gmail.kill_gateway()
    for method, path in (("GET", ""), ("POST", "/start"), ("DELETE", "")):
        response = await e2e_client.request(
            method, CONNECTION + path, headers=registered_user["headers"]
        )
        assert _code(response) == (503, "CONNECTIONS_UNAVAILABLE")


async def test_an_email_is_not_approved_without_a_connection(gmail: GmailStack, chat: Chat) -> None:
    await chat.client.delete(CONNECTION, headers=chat.user["headers"])
    draft = await chat.draft()
    assert draft["route"]["needs_connection"] is True
    assert "sender" not in draft

    refused = await chat.request(
        "POST", json={"decision": "approve", "draft_fingerprint": draft["fingerprint"]}
    )

    assert _code(refused) == (409, "APPROVAL_CONNECTION_REQUIRED")
    assert (await chat.card())["status"] == "waiting"


async def test_reconnecting_needs_a_new_look_at_the_message(gmail: GmailStack, chat: Chat) -> None:
    before = await chat.draft()
    assert before["sender"] == SENDER
    await chat.client.delete(CONNECTION, headers=chat.user["headers"])
    await gmail.connect(chat.client, chat.user)

    refused = await chat.request(
        "POST", json={"decision": "approve", "draft_fingerprint": before["fingerprint"]}
    )
    assert _code(refused) == (409, "APPROVAL_DRAFT_CHANGED")
    assert await gmail.emails() == []


# --- Google's question ----------------------------------------------------------


async def test_approved_and_allowed_it_goes_out_once(
    gmail: GmailStack, chat: Chat, second_registered_user: dict, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    approved = await chat.approve()
    assert (approved["send_outcome"], approved["resume_status"]) == (
        "needs_confirmation",
        "not_resumed",
    )
    assert await gmail.emails() == []
    assert await _answers(chat.conversation_id) == []
    card = await chat.card()
    assert (card["send_outcome"], card["can_retry"]) == ("needs_confirmation", False)

    question = await chat.request("GET", "/confirmation")
    assert question.headers["cache-control"] == "no-store"
    shown = question.json()["data"]
    assert shown["outcome"] == "needs_confirmation"
    assert DRAFT["body"] in shown["text"] and DRAFT["to"] in shown["text"]

    # Nobody else's to see or to answer.
    theirs = Chat(chat.client, second_registered_user, chat.conversation_id)
    theirs.approval_id = chat.approval_id
    assert (await theirs.request("GET", "/confirmation")).status_code == 403
    assert (await theirs.answer(True)).status_code == 403
    assert (await theirs.check_again()).status_code == 403

    # Checking again neither answers nor sends.
    assert (await chat.check_again()).json()["data"]["send_outcome"] == "needs_confirmation"
    assert await gmail.emails() == []

    answers = await asyncio.gather(*(chat.answer(True) for _ in range(4)))

    assert sorted(answer.status_code for answer in answers) == [200, 409, 409, 409]
    (won,) = (answer.json()["data"] for answer in answers if answer.status_code == 200)
    assert (won["send_outcome"], won["resume_status"]) == ("sent", "completed")
    assert await gmail.emails() == [EMAIL]
    assert await _answers(chat.conversation_id) == [FINAL_ANSWER]
    assert _code(await chat.request("GET", "/confirmation")) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    assert _code(await chat.answer(True)) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    assert (await chat.card())["send_outcome"] == "sent"

    secrets = (await gmail.seen())["secrets"]
    for log in (caplog.text, gmail.gateway_log.read_text()):
        for value in (*secrets, SENDER, DRAFT["to"], DRAFT["subject"], DRAFT["body"]):
            assert value not in log


async def test_refused_nothing_goes_out_and_the_chat_goes_on(gmail: GmailStack, chat: Chat) -> None:
    await chat.approve()

    refused = (await chat.answer(False)).json()["data"]

    assert (refused["send_outcome"], refused["resume_status"]) == ("refused", "completed")
    assert (refused["not_sent_reason"], refused["from_own_account"]) == ("user_declined", True)
    card = await chat.card()
    assert (card["not_sent_reason"], card["from_own_account"]) == ("user_declined", True)
    seen = await gmail.seen()
    assert seen["emails"] == [] and "confirm" not in seen["requests"]
    assert _code(await chat.answer(True)) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    assert await gmail.emails() == []


async def test_a_refusal_counts_without_the_gateway(gmail: GmailStack, chat: Chat) -> None:
    await chat.approve()
    gmail.kill_gateway()

    assert (await chat.answer(False)).json()["data"]["send_outcome"] == "refused"
    gmail.stop_gateway()
    await gmail.start_gateway()
    assert _code(await chat.answer(True)) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    assert await gmail.emails() == []


async def test_an_answer_that_could_not_be_passed_on_can_be_given_again(
    gmail: GmailStack, chat: Chat
) -> None:
    await chat.approve()
    gmail.kill_gateway()

    assert _code(await chat.answer(True)) == (503, "CONNECTIONS_UNAVAILABLE")
    assert (await chat.card())["send_outcome"] == "needs_confirmation"

    gmail.stop_gateway()
    await gmail.start_gateway()
    assert (await chat.answer(True)).json()["data"]["send_outcome"] == "sent"
    assert await gmail.emails() == [EMAIL]


async def test_killed_while_google_sends_it_stays_unknown(
    gmail: GmailStack, chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    await chat.approve()
    await gmail.change(held=True)
    answering = asyncio.create_task(chat.answer(True))
    await gmail.google_reached("confirm")
    gmail.kill_gateway()

    answered = await answering
    assert answered.status_code == 200, answered.text
    await gmail.change(held=False)
    gmail.stop_gateway()
    await gmail.start_gateway()

    monkeypatch.setattr(MCPGatewaySettings, "sending_shown_s", 0)
    assert (await chat.card())["send_outcome"] == "unknown"
    for _ in range(2):
        checked = await chat.check_again()
        assert checked.status_code == 409 or (
            checked.json()["data"]["send_outcome"] == "unknown"
        ), checked.text
    assert _code(await chat.answer(True)) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    assert (await gmail.seen())["requests"].count("confirm") == 1


async def test_a_lost_reply_is_cleared_up_without_sending_again(
    gmail: GmailStack, chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gateway sent it, but its answer never reached us."""

    await chat.approve()
    connections = app.state.mcp_gateway.connections
    monkeypatch.setattr(connections, "_send_timeout_s", 0.5)
    await gmail.change(held=True)
    answered = await chat.answer(True)
    assert answered.json()["data"]["send_outcome"] in ("sending", "unknown")
    await gmail.change(held=False)
    async with asyncio.timeout(10):
        while not await gmail.emails():
            await asyncio.sleep(0.05)

    # Once it no longer counts as being sent.
    monkeypatch.setattr(MCPGatewaySettings, "sending_shown_s", 0)
    assert (await chat.card())["can_retry"] is True
    settled = (await chat.check_again()).json()["data"]

    assert (settled["send_outcome"], settled["resume_status"]) == ("sent", "completed")
    assert await gmail.emails() == [EMAIL]
    assert await _answers(chat.conversation_id) == [FINAL_ANSWER]


# --- A connection that ends -----------------------------------------------------


async def test_disconnected_while_google_sends_it_goes_out_once(
    gmail: GmailStack, chat: Chat
) -> None:
    """Too late to stop it. What Google answers still counts."""

    await chat.approve()
    await gmail.change(held=True)
    answering = asyncio.create_task(chat.answer(True))
    await gmail.google_reached("confirm")

    gone = await chat.client.delete(CONNECTION, headers=chat.user["headers"])
    assert gone.status_code == 200, gone.text
    await gmail.change(held=False)
    answered = (await answering).json()["data"]

    assert answered["send_outcome"] in ("sent", "unknown")
    assert _code(await chat.answer(True)) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    seen = await gmail.seen()
    assert (seen["emails"], seen["requests"].count("confirm")) == ([EMAIL], 1)


async def test_disconnected_before_the_answer_it_is_reviewed_again(
    gmail: GmailStack, chat: Chat
) -> None:
    await chat.approve(subject="Edited")
    await chat.client.delete(CONNECTION, headers=chat.user["headers"])

    checked = (await chat.check_again()).json()["data"]
    assert (checked["send_outcome"], checked["not_sent_reason"]) == ("not_sent", "connection_ended")
    assert (checked["can_renew"], checked["can_retry"]) == (True, False)
    assert _code(await chat.answer(True)) == (409, "APPROVAL_NOTHING_TO_CONFIRM")
    old = chat.approval_id

    renewed = await chat.request("POST", "/renew")
    assert renewed.status_code == 200, renewed.text
    chat.approval_id = renewed.json()["data"]["approval_id"]
    assert chat.approval_id != old
    card = await chat.card()
    assert (card["approval_id"], card["status"]) == (chat.approval_id, "waiting")

    # The old card can't do anything any more.
    for path, body in (("/renew", None), ("/resume", None), ("/confirmation", {"allow": True})):
        refused = await chat.client.post(
            f"/api/v1/approvals/{old}{path}", json=body, headers=chat.user["headers"]
        )
        assert refused.status_code == 409, refused.text
    assert await gmail.emails() == []

    await gmail.connect(chat.client, chat.user)
    assert (await chat.draft())["fields"]["subject"] == "Edited"
    assert (await chat.approve(body="New text"))["send_outcome"] == "needs_confirmation"
    assert (await chat.answer(True)).json()["data"]["send_outcome"] == "sent"
    assert await gmail.emails() == [{**EMAIL, "subject": "Edited", "body": "New text"}]


async def test_access_removed_at_google_is_noticed_when_it_is_sent(
    gmail: GmailStack, chat: Chat
) -> None:
    """A gateway that started anew holds no access token, so it has to ask for one."""

    gmail.stop_gateway()
    await gmail.change(forget_tokens=True)
    await gmail.start_gateway()

    async with asyncio.timeout(10):
        while (await chat.request("GET", "/draft")).status_code != 200:
            await asyncio.sleep(0.1)
    approved = await chat.approve()

    assert (approved["send_outcome"], approved["not_sent_reason"]) == (
        "not_sent",
        "connection_ended",
    )
    assert approved["can_renew"] is True
    assert await gmail.emails() == []


async def test_an_address_that_is_not_allowed_says_so(gmail: GmailStack, chat: Chat) -> None:
    approved = await chat.approve(to="stranger@example.org")
    assert (approved["send_outcome"], approved["not_sent_reason"]) == (
        "not_sent",
        "recipient_not_allowed",
    )
    assert "tools/call" not in (await gmail.seen())["requests"]


async def test_a_deleted_conversation_ends_the_question(gmail: GmailStack, chat: Chat) -> None:
    await chat.approve()
    await delete_conversation(chat.client, chat.conversation_id, chat.user)

    answered = await chat.answer(True)

    assert _code(answered) == (409, "APPROVAL_CONVERSATION_DELETED")
    assert await gmail.emails() == []
    assert (await fetch_action(chat.approval_id)).status is AgentActionStatusEnum.EXPIRED
