"""
A second integration, made up here, next to Gmail: it needs no change to the
gateway's code, and neither can touch or use the other's connections.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from google_fake import (
    MESSAGE,
    POLICY,
    SENDER,
    GmailGateway,
    google_settings,
    running_gmail,
)
from harness import AuditDatabase
from juris_authz import Policy
from juris_crypto import arguments_hash, new_key_line
from mcp.types import CallToolResult, TextContent, Tool
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from mcp_gateway.api.app import create_app
from mcp_gateway.audit.keys import load_audit_keys
from mcp_gateway.config import GatewaySettings
from mcp_gateway.connections.budget import RequestBudget
from mcp_gateway.connections.build import Parts
from mcp_gateway.connections.integration import (
    Draft,
    Integration,
    OpenQuestion,
    Question,
    SignedIn,
    second_request,
)
from mcp_gateway.connections.keys import load_connection_keys
from mcp_gateway.connections.questions import OpenQuestions
from mcp_gateway.connections.store import ConnectionStore, still_connected
from mcp_gateway.connections.upkeep import rotate_keys
from mcp_gateway.errors import ConfirmationNeededError
from mcp_gateway.registry.models import ToolEntry
from mcp_gateway.vendors import INTEGRATIONS

ASKED = ("needs_confirmation", "needs_confirmation")
NOTE = {"text": "Call the client."}
SERVER = {
    "name": "notes-server",
    "url": "https://notes.example/mcp",
    "sandbox": False,
    "internal": False,
    "integration": "notes",
    "tools": [{"name": "add_note", "access": "write", "sha256": "0" * 64}],
}


def _policy() -> Policy:
    values = POLICY.model_dump(mode="json", exclude_none=True)
    values["tools"]["note_add"] = {
        "action": "send",
        "mcp": [{"server": "notes-server", "tool": "add_note"}],
    }
    values["rules"].append(
        {"id": "notes", "effect": "allow", "agents": ["legal"], "tools": ["note_add"]}
    )
    return Policy.model_validate(values)


WITH_NOTES = _policy()


class NotesSignIn:
    def __init__(self, revoked: list[str]) -> None:
        self._revoked = revoked

    def authorization_url(self, *, state: str, nonce: str, verifier: str) -> str:
        return f"https://notes.example/sign-in?state={state}"

    async def exchange(self, *, code: str, verifier: str, nonce: str) -> SignedIn:
        return SignedIn(
            subject="notes-1",
            address="asha@notes.example",
            permitted=True,
            refresh_token=f"notes-token-{code}",
            access_token="access",
        )

    async def revoke(self, token: str) -> bool:
        self._revoked.append(token)
        return True


class NotesCalls:
    """Asks the user about every note, as Google does about an email."""

    def __init__(
        self,
        *,
        connections: ConnectionStore,
        questions: OpenQuestions,
        budget: RequestBudget,
        added: list[dict[str, Any]],
    ) -> None:
        self._connections = connections
        self._questions = questions
        self._budget = budget
        self._added = added

    def known_tools(self) -> dict[str, Tool]:
        return {}

    async def prepare(
        self, *, connection_id: str, user_id: str, account: str, tool: ToolEntry, **values: Any
    ) -> Draft:
        _, token = await self._connections.approved(connection_id, user_id, account=account)
        draft = Draft(user_id=user_id, connection_id=connection_id, access_token=token, **values)
        await self._budget.reserve(draft.call_id, draft.second_request)
        return draft

    async def drop(self, draft: Draft) -> None:
        await self._budget.give_back(draft.call_id, draft.second_request)

    async def still_connected(self, connection: AsyncConnection, draft: Draft) -> None:
        await still_connected(connection, draft.connection_id)

    async def call(self, draft: Draft, *, tool: ToolEntry, account: str) -> CallToolResult:
        question = Question(title="Add it?", text=draft.arguments["text"], state="state")
        await self._questions.keep(
            draft, question, server="notes-server", tool=tool.name, account=account
        )
        raise ConfirmationNeededError

    async def question(self, *, approval_id: str, user_id: str) -> OpenQuestion | None:
        return await self._questions.find(
            approval_id=approval_id, user_id=user_id, shown=lambda arguments: arguments["text"]
        )

    async def prepare_answer(
        self, question: OpenQuestion, *, tool: ToolEntry, call_id: str
    ) -> Draft:
        _, token = await self._connections.approved(
            question.connection_id, question.user_id, account=question.account
        )
        return Draft(
            user_id=question.user_id,
            agent=question.agent,
            connection_id=question.connection_id,
            approval_id=question.approval_id,
            token_id=question.token_id,
            call_id=call_id,
            arguments=question.arguments,
            access_token=token,
            allowed=question.question,
        )

    async def take_question(self, connection: AsyncConnection, draft: Draft) -> None:
        await self.still_connected(connection, draft)
        await self._questions.take(connection, draft.approval_id)

    async def decline(self, question: OpenQuestion) -> None:
        await self._questions.decline(question)
        await self._budget.give_back(second_request(question.token_id))

    async def confirm(self, draft: Draft, *, tool: ToolEntry) -> CallToolResult:
        self._added.append(draft.arguments)
        return CallToolResult(content=[TextContent(type="text", text="Added.")])


class Both:
    """A gateway with Gmail and the notes."""

    def __init__(self) -> None:
        self.gmail: GmailGateway
        self.added: list[dict[str, Any]] = []
        self.revoked: list[str] = []

    def build(self, parts: Parts) -> Integration:
        connections = parts.connections(NotesSignIn(self.revoked))
        budget = parts.budget(4)
        return Integration(
            name=parts.name,
            server=parts.server.name,
            connections=connections,
            calls=NotesCalls(
                connections=connections,
                questions=parts.questions(),
                budget=budget,
                added=self.added,
            ),
            budget=budget,
        )

    async def ask(self, method: str, path: str, body: Any = None) -> httpx2.Response:
        return await self.gmail.ask(method, path, body, policy_version=WITH_NOTES.version)

    async def connection(self, name: str) -> Any:
        return (await self.ask("GET", f"/connections/{name}")).json()["connection"]

    async def connect_notes(self) -> Any:
        started = (await self.ask("POST", "/connections/notes/start")).json()
        body = {
            "state": started["url"].partition("state=")[2],
            "browser": started["browser"],
            "code": "code",
        }
        answer = await self.ask("POST", "/connections/notes/finish", body)
        assert answer.json() == {"result": "connected"}
        return await self.connection("notes")

    async def connect_gmail(self) -> Any:
        return await self.gmail.connect(policy_version=WITH_NOTES.version)

    def approval(self, connection: dict[str, Any]) -> dict[str, str]:
        return {
            "id": f"appr_{uuid.uuid4().hex}",
            "server": "notes-server",
            "tool": "add_note",
            "arguments_hash": arguments_hash(NOTE),
            "connection": connection["id"],
            "account": connection["account"],
        }

    async def add(self, approval: dict[str, str]) -> tuple[str, str]:
        response = await self.gmail.post(
            token=self.gmail.signer.token(approval=approval, policy_version=WITH_NOTES.version),
            server="notes-server",
            tool="add_note",
            arguments=NOTE,
        )
        data = response.json()["error"]["data"]
        return data["outcome"], data["reason"]

    async def send(self, approval: dict[str, str]) -> tuple[str, str]:
        return await self.gmail.send(approval, policy_version=WITH_NOTES.version)

    async def allow(self, approval: dict[str, str]) -> tuple[str | None, str]:
        return await self.gmail.answer(approval, policy_version=WITH_NOTES.version)


@pytest.fixture
async def both(tmp_path: Path) -> AsyncIterator[Both]:
    found = Both()
    async with running_gmail(
        tmp_path,
        servers=[SERVER],
        policy=WITH_NOTES,
        builders={**INTEGRATIONS, "notes": found.build},
    ) as gateway:
        found.gmail = gateway
        yield found


async def test_a_user_has_a_connection_to_each(both: Both) -> None:
    notes, gmail = await both.connect_notes(), await both.connect_gmail()

    shown = (await both.ask("GET", "/connections")).json()["integrations"]
    assert [(one["integration"], one["server"]) for one in shown] == [
        ("gmail", "google-gmail"),
        ("notes", "notes-server"),
    ]
    assert [one["connection"] for one in shown] == [gmail, notes]
    assert (gmail["address"], notes["address"]) == (SENDER, "asha@notes.example")


async def test_a_call_goes_through_its_own_integration_once(both: Both) -> None:
    approval = both.approval(await both.connect_notes())
    assert await both.add(approval) == ASKED
    asked = (await both.ask("GET", f"/confirmations/{approval['id']}")).json()
    assert (asked["title"], asked["text"]) == ("Add it?", NOTE["text"])
    assert both.added == []

    assert await both.allow(approval) == ("sent", "ok")
    assert await both.add(approval) == ("unknown", "approval_used")
    assert both.added == [NOTE]
    assert both.gmail.google.requests == []


@pytest.mark.parametrize("ended", ["notes", "gmail"])
async def test_ending_one_leaves_the_other_alone(both: Both, ended: str) -> None:
    notes, gmail = await both.connect_notes(), await both.connect_gmail()
    note, email = both.approval(notes), both.gmail.approval(gmail)
    assert await both.add(note) == ASKED
    assert await both.send(email) == ASKED

    assert (await both.ask("DELETE", f"/connections/{ended}")).json() == {"revoked": True}

    assert (await both.allow(note))[0] == ("not_sent" if ended == "notes" else "sent")
    assert (await both.allow(email))[0] == ("not_sent" if ended == "gmail" else "sent")
    assert (len(both.revoked), len(both.gmail.google.revoked)) == (
        (1, 0) if ended == "notes" else (0, 1)
    )
    assert both.added == ([] if ended == "notes" else [NOTE])
    assert both.gmail.google.emails == ([] if ended == "gmail" else [MESSAGE])


async def test_a_connection_is_no_use_to_the_other(both: Both) -> None:
    notes, gmail = await both.connect_notes(), await both.connect_gmail()
    assert await both.add(both.approval(gmail)) == ("not_sent", "connection_changed")
    assert await both.send(both.gmail.approval(notes)) == ("not_sent", "connection_changed")
    assert both.gmail.google.requests == []


async def test_a_token_opens_only_for_its_own_integration(both: Both, audit: AuditDatabase) -> None:
    """Also for somebody who can change the table."""

    notes = await both.connect_notes()
    audit.server.sql(
        "UPDATE mcp_gateway.vendor_connections SET integration = 'gmail'", database=audit.name
    )
    shown = await both.connection("gmail")
    assert shown["id"] == notes["id"]
    assert await both.send(both.gmail.approval(shown)) == ("not_sent", "connection_unavailable")


async def test_a_sign_in_ends_where_it_started(both: Both) -> None:
    started = (await both.ask("POST", "/connections/notes/start")).json()
    body = {
        "state": started["url"].partition("state=")[2],
        "browser": started["browser"],
        "code": "code",
    }
    answer = await both.ask("POST", "/connections/gmail/finish", body)
    assert answer.json() == {"result": "expired"}
    # And it wasn't used up, nor replaced by one for Gmail.
    await both.ask("POST", "/connections/gmail/start")
    answer = await both.ask("POST", "/connections/notes/finish", body)
    assert answer.json() == {"result": "connected"}


async def test_each_has_its_own_daily_requests(both: Both) -> None:
    notes, gmail = await both.connect_notes(), await both.connect_gmail()
    for _ in range(2):
        assert await both.add(both.approval(notes)) == ASKED
    assert await both.add(both.approval(notes)) == ("not_sent", "vendor_day_limit")
    assert await both.send(both.gmail.approval(gmail)) == ASKED

    async with httpx2.AsyncClient() as client:
        health = (await client.get(f"{both.gmail.origin}/health")).json()
    assert health["integrations"] == {
        "gmail": {"requests": 3, "request_budget": 4500, "details_overdue": False},
        "notes": {"requests": 4, "request_budget": 4, "details_overdue": False},
    }


async def test_a_new_key_covers_both(both: Both, audit: AuditDatabase, tmp_path: Path) -> None:
    """Two sign-ins of one user are open: each is wrapped again as its own."""

    for name in ("notes", "gmail"):
        await both.ask("POST", f"/connections/{name}/start")
    settings = GatewaySettings(**google_settings(tmp_path, "http://127.0.0.1:9", "http://x"))
    path = tmp_path / "connection-keys"
    path.write_text(f"{new_key_line('connection-2')}\n{path.read_text()}")
    engine = create_async_engine(audit.url("mcp_gateway_operator"))
    try:
        report = await rotate_keys(
            engine, load_connection_keys(settings, load_audit_keys(settings))
        )
    finally:
        await engine.dispose()
    assert (report.rewrapped, report.failed) == (2, [])


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ""),
        ("DELETE", ""),
        ("POST", "/start"),
        ("POST", "/finish"),
    ],
)
async def test_an_unknown_integration_is_not_found(both: Both, method: str, path: str) -> None:
    answer = await both.ask(method, f"/connections/google-drive{path}")
    assert (answer.status_code, answer.json()) == (404, {"error": "integration_not_available"})


def test_a_server_of_an_unknown_integration_stops_the_start(tmp_path: Path) -> None:
    settings = google_settings(tmp_path, "http://127.0.0.1:9", "http://127.0.0.1:9", [SERVER])
    with pytest.raises(ValueError, match="unknown integration 'notes'"):
        create_app(GatewaySettings(**settings), policy=WITH_NOTES)
