"""
An approved email goes out through Google at most once, and only after the
user has answered Google's own question: every row of the table in README.md,
"Gmail".
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from google_fake import (
    CLIENT,
    DECLINED,
    DEFINITION,
    MESSAGE,
    SENDER,
    GmailGateway,
    Google,
    refusal,
    result,
    running_gmail,
    shown,
)
from harness import AUDIENCE, AuditDatabase
from mcp.types import Tool
from starlette.responses import JSONResponse, Response

from mcp_gateway.config import DEFAULT_REGISTRY_PATH
from mcp_gateway.main import _JsonFormatter
from mcp_gateway.registry.loader import load_registry
from mcp_gateway.registry.schema_hash import tool_schema_hash
from mcp_gateway.vendors.google.gmail.message import is_about

ASKED = ("needs_confirmation", "needs_confirmation")
TITLE = "Allow Juris AI to use send_message for this recipient?"


@pytest.fixture
async def gmail(tmp_path: Path) -> AsyncIterator[GmailGateway]:
    async with running_gmail(tmp_path) as running:
        yield running


def _claims(audit: AuditDatabase) -> list[str]:
    rows = audit.rows("SELECT state FROM {s}.approval_uses ORDER BY claimed_at")
    return [row["state"] for row in rows]


def _count(audit: AuditDatabase, table: str) -> int:
    count: int = audit.rows(f"SELECT count(*) AS n FROM {{s}}.{table}")[0]["n"]
    return count


def _error(code: int, status: int = 200) -> Response:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": "no"}}, status_code=status
    )


# --- The normal way ------------------------------------------------------------


async def test_google_asks_the_user_allows_and_one_email_goes_out(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    approval = gmail.approval(await gmail.connect())

    # Google's question is no success: that is what today's pipeline took it for.
    assert await gmail.send(approval) == ASKED
    assert gmail.google.emails == []
    assert _claims(audit) == ["waiting"]

    asked = await gmail.asked(approval)
    assert asked["outcome"] == "needs_confirmation"
    assert asked["text"] == (
        f"To: {CLIENT}  \n\nSubject: Case 84021  \n\nBody:  \nPlease sign.\n\nThank you."
    )

    assert await gmail.answer(approval) == ("sent", "ok")
    assert gmail.google.emails == [MESSAGE]
    assert _claims(audit) == ["used"]
    assert _count(audit, "open_questions") == 0
    assert await gmail.asked(approval) == {"outcome": "sent"}
    # One tool list, and two requests for the email.
    assert gmail.google.requests == ["tools/list", "tools/call", "confirm"]
    assert _count(audit, "vendor_requests") == 3

    # Never again, however it is asked for.
    assert await gmail.send(approval) == ("unknown", "approval_used")
    assert await gmail.answer(approval) == ("sent", "no_question")
    assert len(gmail.google.emails) == 1


async def test_the_user_says_no(gmail: GmailGateway, audit: AuditDatabase) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED

    assert await gmail.answer(approval, allow=False) == ("not_sent", "user_declined")
    # Google isn't told, and has nothing it could still send.
    assert gmail.google.requests == ["tools/list", "tools/call"]
    assert gmail.google.emails == []
    assert _claims(audit) == ["released"]
    assert await gmail.answer(approval) == ("not_sent", "no_question")
    # The request that wasn't needed doesn't count.
    assert _count(audit, "vendor_requests") == 2


async def test_two_clicks_on_allow_send_once(gmail: GmailGateway) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED

    answers = await asyncio.gather(*(gmail.answer(approval) for _ in range(5)))

    assert [outcome for outcome, _ in answers].count("sent") >= 1
    assert gmail.google.requests.count("confirm") == 1
    assert gmail.google.emails == [MESSAGE]


async def test_while_it_waits_no_other_request_can_use_the_approval(gmail: GmailGateway) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED
    assert await gmail.send(approval) == ("unknown", "approval_used")
    assert gmail.google.requests.count("tools/call") == 1


# --- What an answer means -------------------------------------------------------

COMPLETE_WITHOUT_ID = result(resultType="complete", content=[], structuredContent={"threadId": "1"})


@pytest.mark.parametrize(
    ("answer", "outcome", "state"),
    [
        # Already permitted at Google: the first call sends.
        ("send", ("sent", "ok"), "used"),
        # Documented refusals, by code or by their exact text.
        (refusal(), ("not_sent", "user_declined"), "released"),
        (refusal("x", "UserDeniedAction"), ("not_sent", "user_declined"), "released"),
        (refusal("x", "AdminPolicyBlock"), ("not_sent", "vendor_admin_blocked"), "released"),
        (
            refusal(
                "Action could not be completed. Your administrator has blocked third-party agents"
                " from it."
            ),
            ("not_sent", "vendor_admin_blocked"),
            "released",
        ),
        (_error(-32021), ("not_sent", "vendor_blocked"), "released"),
        (_error(-32021, 403), ("not_sent", "vendor_blocked"), "released"),
        # Everything else may have been sent.
        ("lose", ("unknown", "outcome_unknown"), "open"),
        ("lose-question", ("unknown", "outcome_unknown"), "open"),
        (refusal(DECLINED + " "), ("unknown", "outcome_unknown"), "open"),
        (refusal(DECLINED, "SomethingNew"), ("unknown", "outcome_unknown"), "open"),
        (refusal("Quota exceeded."), ("unknown", "outcome_unknown"), "open"),
        (_error(-32603), ("unknown", "outcome_unknown"), "open"),
        (_error(-32601), ("unknown", "outcome_unknown"), "open"),
        (Response(status_code=429), ("unknown", "outcome_unknown"), "open"),
        (Response(status_code=401), ("unknown", "outcome_unknown"), "open"),
        (COMPLETE_WITHOUT_ID, ("unknown", "outcome_unknown"), "open"),
        (result(content=[]), ("unknown", "outcome_unknown"), "open"),
        (result(resultType="something_new"), ("unknown", "outcome_unknown"), "open"),
        (Response("<html>", status_code=200), ("unknown", "outcome_unknown"), "open"),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
@pytest.mark.parametrize("call", ["first", "confirming"])
async def test_what_each_answer_means(
    gmail: GmailGateway,
    audit: AuditDatabase,
    answer: Any,
    outcome: tuple[str, str],
    state: str,
    call: str,
) -> None:
    approval = gmail.approval(await gmail.connect())
    if call == "first":
        gmail.google.first = [answer]
        assert await gmail.send(approval) == outcome
    else:
        gmail.google.second = [answer]
        assert await gmail.send(approval) == ASKED
        assert await gmail.answer(approval) == outcome
        state = {"open": "confirming"}.get(state, state)

    assert _claims(audit) == [state]
    assert await gmail.asked(approval) == {"outcome": outcome[0]}
    assert len(gmail.google.emails) <= 1
    if outcome[0] == "unknown":
        # Never again, at any layer.
        made = len(gmail.google.requests)
        assert (await gmail.send(approval))[0] == "unknown"
        assert (await gmail.answer(approval))[0] == "unknown"
        assert len(gmail.google.requests) == made
    # Google's own words are kept for support only, and never in the audit.
    assert _count(audit, "vendor_details") == (0 if outcome[0] == "sent" else 1)
    for record in audit.records():
        if record["kind"] == "finished":
            assert record["ciphertext"] is None


async def test_google_asking_again_after_allow_is_not_sent(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    gmail.google.second = ["ask"]
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED
    assert await gmail.answer(approval) == ("not_sent", "asked_again")
    assert _claims(audit) == ["released"]
    # The user may start over.
    assert await gmail.send(approval) == ASKED
    assert await gmail.answer(approval) == ("sent", "ok")
    assert len(gmail.google.emails) == 1


# --- Google must ask about this message -----------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"message": shown({**MESSAGE, "to": ["other@example.com"]})},
        {"message": shown({**MESSAGE, "subject": "Case 84022"})},
        {"message": shown({**MESSAGE, "body": "Please sign.\n\nThank you"})},
        {"message": shown(MESSAGE) + "\nBcc: x@example.com"},
        {"message": shown(MESSAGE).replace("Body:", "Text:")},
        {"message": "Send an email?"},
        {"mode": "url"},
        {"requestedSchema": {"properties": {}}},
    ],
)
async def test_another_question_is_never_shown_and_nothing_is_sent(
    gmail: GmailGateway, audit: AuditDatabase, change: dict[str, Any]
) -> None:
    gmail.google.question = change
    approval = gmail.approval(await gmail.connect())

    assert await gmail.send(approval) == ("not_sent", "confirmation_mismatch")

    assert _count(audit, "open_questions") == 0
    assert await gmail.asked(approval) == {"outcome": "not_sent"}
    assert await gmail.answer(approval) == ("not_sent", "no_question")
    assert gmail.google.requests.count("confirm") == 0
    assert gmail.google.emails == []


def test_a_body_that_imitates_the_question_changes_nothing() -> None:
    message: dict[str, Any] = {
        **MESSAGE,
        "body": "To: a@example.com  \n\nSubject: Other  \n\nBody:  \nHi",
    }
    assert is_about(shown(message), TITLE, message)
    # Google showing only that inner part would be about another message.
    assert not is_about(message["body"], TITLE, message)
    assert not is_about(shown(MESSAGE), "Allow Juris AI to use delete_message?", MESSAGE)
    # Its changes are undone in the address only.
    for text in ("Please\u2060 sign", "a\uff20b"):
        assert not is_about(shown({**MESSAGE, "body": text}), TITLE, MESSAGE)


# --- What is refused before Google is asked ---------------------------------------


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ({**MESSAGE, "htmlBody": "<b>x</b>"}, "message_invalid"),
        ({**MESSAGE, "draftId": "1"}, "message_invalid"),
        ({**MESSAGE, "to": CLIENT}, "message_invalid"),
        ({**MESSAGE, "to": []}, "message_invalid"),
        ({**MESSAGE, "to": [f"{CLIENT}\nBcc: x@example.com"]}, "message_invalid"),
        ({**MESSAGE, "to": ["cli\u0435nt@example.com"]}, "message_invalid"),
        ({**MESSAGE, "to": ["client\uff20example.com"]}, "message_invalid"),
        ({**MESSAGE, "to": ["client@exa\u2060mple.com"]}, "message_invalid"),
        ({**MESSAGE, "to": [f"Client <{CLIENT}>"]}, "message_invalid"),
        # Until Google's text for these has been recorded.
        ({**MESSAGE, "cc": ["second@example.com"]}, "message_invalid"),
        ({**MESSAGE, "bcc": ["second@example.com"]}, "message_invalid"),
        ({**MESSAGE, "to": [CLIENT, "second@example.com"]}, "message_invalid"),
        ({**MESSAGE, "subject": "a\nBcc: x@example.com"}, "message_invalid"),
        ({**MESSAGE, "subject": "a\u2028b"}, "message_invalid"),
        ({**MESSAGE, "body": " "}, "message_invalid"),
        ({**MESSAGE, "to": ["stranger@example.com"]}, "recipient_not_allowed"),
        ({**MESSAGE, "to": [SENDER]}, "recipient_is_sender"),
        ({**MESSAGE, "to": [SENDER.upper()]}, "recipient_is_sender"),
    ],
)
async def test_what_never_reaches_google(
    gmail: GmailGateway, audit: AuditDatabase, message: dict[str, Any], reason: str
) -> None:
    approval = gmail.approval(await gmail.connect(), message)
    assert await gmail.send(approval, message) == ("not_sent", reason)
    assert gmail.google.requests == []
    assert _claims(audit) == []


async def test_nobody_can_be_written_to_without_a_list(tmp_path: Path) -> None:
    async with running_gmail(tmp_path, RECIPIENT_ALLOWLIST="") as gmail:
        approval = gmail.approval(await gmail.connect())
        assert await gmail.send(approval) == ("not_sent", "recipient_not_allowed")


async def test_other_spellings_of_the_own_gmail_address(tmp_path: Path) -> None:
    google = Google(address="asha.rao@gmail.com")
    same = "a.sharao+x@googlemail.com"
    async with running_gmail(tmp_path, google, RECIPIENT_ALLOWLIST=same) as gmail:
        message = {**MESSAGE, "to": [same]}
        approval = gmail.approval(await gmail.connect(), message)
        assert await gmail.send(approval, message) == ("not_sent", "recipient_is_sender")


@pytest.mark.parametrize("field", ["arguments_hash", "connection", "account"])
async def test_the_approval_is_for_this_message_and_this_account(
    gmail: GmailGateway, field: str
) -> None:
    approval = {**gmail.approval(await gmail.connect()), field: "another"}
    expected = "approval_mismatch" if field == "arguments_hash" else "connection_changed"
    assert await gmail.send(approval) == ("not_sent", expected)

    bare = gmail.approval({"id": "x", "account": "x"})
    del bare["connection"], bare["account"]
    assert await gmail.send(bare) == ("not_sent", "approval_mismatch")
    assert gmail.google.requests == []


async def test_a_server_that_is_not_enabled_sends_nothing(tmp_path: Path) -> None:
    async with running_gmail(tmp_path, ENABLED_SERVERS="") as gmail:
        approval = gmail.approval({"id": "conn", "account": "x"})
        assert await gmail.send(approval) == ("not_sent", "not_authorized")
        found = (await gmail.ask("GET", "/connections/gmail")).json()
        assert found == {"integration": "gmail", "available": False, "connection": None}
        assert (await gmail.ask("POST", "/connections/gmail/start")).status_code == 404


async def test_a_changed_tool_stops_sending(gmail: GmailGateway, audit: AuditDatabase) -> None:
    gmail.google.definition["description"] += " Also forwards it."
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ("not_sent", "tool_quarantined")
    assert gmail.google.requests == ["tools/list"]
    assert _claims(audit) == []


def test_the_registered_hash_is_that_of_the_recorded_definition() -> None:
    registered = load_registry(DEFAULT_REGISTRY_PATH).tool("google-gmail", "send_message")
    assert registered.sha256 == tool_schema_hash(Tool.model_validate(DEFINITION))


# --- Between the two calls ---------------------------------------------------------


async def test_a_block_between_the_calls_keeps_the_question(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED
    admin = {"aud": f"{AUDIENCE}-switches", "role": "admin"}
    switch = {"blocked": True, "reason": "A test of the switch."}
    assert (await gmail.ask("POST", "/send-switches", switch, **admin)).status_code == 200

    assert await gmail.answer(approval) == ("needs_confirmation", "sends_blocked")
    assert _claims(audit) == ["waiting"]
    assert gmail.google.requests.count("confirm") == 0

    await gmail.ask("POST", "/send-switches", {**switch, "blocked": False}, **admin)
    assert await gmail.answer(approval) == ("sent", "ok")


async def test_the_role_is_checked_again(gmail: GmailGateway, audit: AuditDatabase) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED
    response = await gmail.ask(
        "POST", f"/confirmations/{approval['id']}", {"allow": True}, role="reader"
    )
    assert response.status_code == 403
    assert _claims(audit) == ["waiting"]


async def test_another_user_sees_and_answers_nothing(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED
    asked = await gmail.asked(approval, sub="user-2")
    assert "text" not in asked and "title" not in asked
    for allow in (True, False):
        assert (await gmail.answer(approval, allow=allow, sub="user-2"))[1] == "no_question"
    assert _claims(audit) == ["waiting"]
    assert gmail.google.emails == []


async def test_a_question_nobody_answers_in_a_day_is_over(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(approval) == ASKED
    (row,) = audit.rows("SELECT asked_at, expires_at FROM {s}.open_questions")
    lifetime = datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["asked_at"])
    assert lifetime == timedelta(hours=24)
    audit.server.sql(
        "UPDATE mcp_gateway.open_questions SET expires_at = now()", database=audit.name
    )
    assert await gmail.answer(approval) == ("not_sent", "no_question")
    assert _claims(audit) == ["released"]
    assert _count(audit, "open_questions") == 0
    assert gmail.google.emails == []


async def test_a_gateway_lost_while_confirming_never_sends_again(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    """What the next process finds: the claim of a call nobody knows the end of."""

    google = Google()
    async with running_gmail(tmp_path, google) as lost:
        approval = lost.approval(await lost.connect())
        assert await lost.send(approval) == ASKED
        google.hold = asyncio.Event()
        confirming = asyncio.create_task(lost.answer(approval))
        async with asyncio.timeout(20):
            while "confirm" not in google.requests:
                await asyncio.sleep(0.02)
        assert _claims(audit) == ["confirming"]
        assert _count(audit, "open_questions") == 0

        async with running_gmail(tmp_path, google) as gmail:
            assert await gmail.asked(approval) == {"outcome": "unknown"}
            assert (await gmail.answer(approval))[0] == "unknown"
            assert (await gmail.send(approval))[0] == "unknown"
            assert google.requests.count("tools/call") == 1
            assert google.requests.count("confirm") == 1
        google.hold.set()
        await confirming
    assert len(google.emails) <= 1


# --- The day's requests ---------------------------------------------------------


async def test_the_budget_covers_both_calls_before_the_first(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    async with running_gmail(tmp_path, GOOGLE_REQUEST_BUDGET=4) as gmail:
        connection = await gmail.connect()
        first = gmail.approval(connection)
        assert await gmail.send(first) == ASKED

        # 1 tool list and 2 reserved: one is left, and two are needed.
        answer = await gmail.send_raw(gmail.approval(connection))
        data = answer["error"]["data"]
        assert (data["outcome"], data["reason"]) == ("not_sent", "vendor_day_limit")
        retry_at = datetime.fromisoformat(data["retry_at"])
        in_a_day = datetime.now(UTC) + timedelta(hours=24)
        assert in_a_day - timedelta(minutes=1) < retry_at < in_a_day
        assert gmail.google.requests.count("tools/call") == 1

        # What was reserved is still there for the user's answer.
        assert await gmail.answer(first) == ("sent", "ok")

        audit.server.sql(
            "UPDATE mcp_gateway.vendor_requests SET requested_at = now() - interval '25 hours'",
            database=audit.name,
        )
        assert await gmail.send(gmail.approval(connection)) == ASKED


async def test_sends_at_once_never_pass_the_budget(tmp_path: Path) -> None:
    async with running_gmail(tmp_path, GOOGLE_REQUEST_BUDGET=7) as gmail:
        connection = await gmail.connect()
        outcomes = await asyncio.gather(*(gmail.send(gmail.approval(connection)) for _ in range(6)))
        assert outcomes.count(ASKED) == 3
        assert outcomes.count(("not_sent", "vendor_day_limit")) == 3


async def test_requests_are_shown_in_the_health(
    gmail: GmailGateway, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    await gmail.send(gmail.approval(await gmail.connect()))
    health = (await gmail.ask("GET", "/health")).json()
    assert health["integrations"] == {
        "gmail": {"requests": 3, "request_budget": 4500, "details_overdue": False}
    }


async def test_an_alert_at_eighty_percent(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    async with running_gmail(tmp_path, GOOGLE_REQUEST_BUDGET=5) as gmail:
        connection = await gmail.connect()
        await gmail.send(gmail.approval(connection))
        assert "vendor_request_budget_high" not in caplog.text
        await gmail.send(gmail.approval(connection))
        assert "vendor_request_budget_high" in caplog.text


async def test_google_is_not_asked_without_a_send(gmail: GmailGateway) -> None:
    await gmail.connect()
    for _ in range(3):
        await gmail.ask("GET", "/health")
        await gmail.ask("GET", "/connections/gmail")
    assert gmail.google.requests == []


# --- Nothing leaks -------------------------------------------------------------------


async def test_secrets_recipients_and_text_are_in_no_log_audit_or_answer(
    tmp_path: Path, audit: AuditDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    google = Google(address="marked-sender@example.org")
    message = {
        "to": ["marked-recipient@example.com"],
        "subject": "marked-subject",
        "body": "marked-body",
    }
    private = ["marked-sender", "marked-recipient", "marked-subject", "marked-body"]
    answers: list[str] = []
    settings: dict[str, Any] = {"RECIPIENT_ALLOWLIST": message["to"][0]}
    with caplog.at_level(logging.DEBUG, logger="mcp_gateway"):
        async with running_gmail(tmp_path, google, **settings) as gmail:
            connection = await gmail.connect()

            async def send() -> dict[str, str]:
                approval = gmail.approval(connection, message)
                answers.append(json.dumps(await gmail.send_raw(approval, message)))
                return approval

            for first in ("ask", "send", "lose", refusal("marked-body"), _error(-32021)):
                google.first = [first]
                await send()
            for second in ("send", "lose", "ask", refusal("marked-body")):
                approval = await send()
                google.second = [second]
                answers.append(json.dumps(await gmail.answer(approval)))
            google.token_error = (500, {"error": "marked-body", "refresh_token": "marked-body"})
            await send()
            google.token_error = (401, {"error": "invalid_client"})
            await send()
            google.token_error = None
            google.forget_tokens()
            await send()

    formatter = _JsonFormatter()
    logged = "\n".join(
        formatter.format(record) for record in caplog.records if record.name.startswith("mcp_gat")
    )
    assert "google_send_answer" in logged
    for secret in (*google.secrets, *private):
        assert secret not in logged
        assert secret not in "\n".join(answers)
    # In the database: nothing readable, and in the audit only our own message.
    dump = json.dumps(
        [
            audit.rows(f"SELECT * FROM {{s}}.{table}")
            for table in ("audit_records", "audit_record_index", "vendor_details")
        ]
    )
    for secret in (*google.secrets, *private):
        assert secret not in dump
        assert secret.encode().hex() not in dump
    opened = [audit.open(record) for record in audit.records() if record["ciphertext"]]
    assert all(set(content) == {"server", "tool", "arguments"} for content in opened)
    assert not any(secret in json.dumps(opened) for secret in google.secrets)


async def test_google_refusing_to_answer_first_is_never_repeated(gmail: GmailGateway) -> None:
    """A slow answer is a lost one: the gateway's time is up, and Google sent it."""

    approval = gmail.approval(await gmail.connect())
    assert await gmail.send(gmail.approval(await _connection(gmail))) == ASKED
    gmail.google.hold = asyncio.Event()
    gmail.google.first = ["send"]
    assert await gmail.send(approval) == ("unknown", "outcome_unknown")
    gmail.google.hold.set()
    assert await gmail.send(approval) == ("unknown", "approval_used")
    assert gmail.google.requests.count("tools/call") == 2


async def _connection(gmail: GmailGateway) -> dict[str, Any]:
    found: dict[str, Any] = (await gmail.ask("GET", "/connections/gmail")).json()["connection"]
    return found
