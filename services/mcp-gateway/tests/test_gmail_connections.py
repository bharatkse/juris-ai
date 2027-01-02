"""Connecting a user's Gmail account, and ending that without a send under way."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from google_fake import (
    EMAIL_SCOPE,
    POLICY,
    SEND_SCOPE,
    SENDER,
    GmailGateway,
    Google,
    google_settings,
    running_gmail,
)
from harness import AuditDatabase
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import create_async_engine

from mcp_gateway.api.app import create_app
from mcp_gateway.audit.keys import AuditConfigurationError
from mcp_gateway.config import GatewaySettings

TABLES = ("vendor_connections", "connection_flows", "open_questions", "vendor_details")
BEFORE_GMAIL = "db391a9c1345"
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


@pytest.fixture
async def gmail(tmp_path: Path) -> AsyncIterator[GmailGateway]:
    async with running_gmail(tmp_path) as running:
        yield running


def _rows(audit: AuditDatabase, table: str) -> list[dict[str, Any]]:
    return audit.rows(f"SELECT * FROM {{s}}.{table}")


async def _shown(gmail: GmailGateway, **claims: Any) -> Any:
    return (await gmail.ask("GET", "/connections/gmail", **claims)).json()["connection"]


# --- Signing in ------------------------------------------------------------------


async def test_a_sign_in_stores_one_connection_and_no_readable_secret(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    assert await _shown(gmail) is None
    connection = await gmail.connect()

    assert connection["address"] == SENDER
    assert connection["active"] is True
    assert connection["account"] != SENDER
    (row,) = _rows(audit, "vendor_connections")
    assert (row["id"], row["user_id"]) == (connection["id"], "user-1")
    stored = json.dumps([_rows(audit, table) for table in TABLES], default=str)
    for secret in gmail.google.secrets:
        assert secret not in stored
        assert secret.encode().hex() not in stored
    # The sign-in itself is gone.
    assert _rows(audit, "connection_flows") == []
    # Another user has none.
    assert await _shown(gmail, sub="user-2") is None


@pytest.mark.parametrize(
    ("scopes", "result"),
    [
        (f"openid {EMAIL_SCOPE}", "sending_not_allowed"),
        (f"openid {EMAIL_SCOPE} {SEND_SCOPE} https://mail.google.com/", "refused"),
        (f"openid {EMAIL_SCOPE} {SEND_SCOPE} {READ_SCOPE}", "refused"),
    ],
)
async def test_only_exactly_these_permissions_are_kept(
    gmail: GmailGateway, audit: AuditDatabase, scopes: str, result: str
) -> None:
    gmail.google.scopes = scopes
    assert await gmail.finish() == result
    assert _rows(audit, "vendor_connections") == []
    assert len(gmail.google.revoked) == 1


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://accounts.example.com"},
        {"aud": "another-client"},
        {"azp": "another-client"},
        {"exp": 1},
        {"nonce": "another"},
        {"email_verified": False},
        {"email": "asha\uff20example.org"},
        {"email": "asha@example.org\nBcc: x@example.com"},
    ],
    ids=["iss", "aud", "azp", "exp", "nonce", "unverified", "look-alike", "line-break"],
)
async def test_an_identity_that_does_not_check_out_is_refused(
    gmail: GmailGateway, audit: AuditDatabase, claims: dict[str, Any]
) -> None:
    gmail.google.claims = claims
    assert await gmail.finish() == "refused"
    assert _rows(audit, "vendor_connections") == []
    # What Google had granted is given back.
    assert len(gmail.google.revoked) == 1


async def test_an_identity_signed_by_someone_else_is_refused(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    gmail.google.published = Google().key
    assert await gmail.finish() == "refused"
    assert _rows(audit, "vendor_connections") == []


@pytest.mark.parametrize("wrong", ["state", "browser", "user"])
async def test_a_sign_in_belongs_to_its_browser_and_user_and_works_once(
    gmail: GmailGateway, audit: AuditDatabase, wrong: str
) -> None:
    started = (await gmail.ask("POST", "/connections/gmail/start")).json()
    body = {**gmail.google.sign_in(started["url"]), "browser": started["browser"]}
    path = "/connections/gmail/finish"

    if wrong == "user":
        answer = await gmail.ask("POST", path, body, sub="user-2")
    else:
        answer = await gmail.ask("POST", path, {**body, wrong: "another"})
    assert answer.json() == {"result": "expired"}
    assert _rows(audit, "vendor_connections") == []

    await gmail.ask("POST", path, body)
    # Whatever came of it, it can't be used again.
    assert (await gmail.ask("POST", path, body)).json() == {"result": "expired"}


async def test_a_sign_in_is_over_after_ten_minutes(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    started = (await gmail.ask("POST", "/connections/gmail/start")).json()
    body = {**gmail.google.sign_in(started["url"]), "browser": started["browser"]}
    audit.server.sql(
        "UPDATE mcp_gateway.connection_flows SET expires_at = expires_at - interval '10 minutes'",
        database=audit.name,
    )
    answer = await gmail.ask("POST", "/connections/gmail/finish", body)
    assert answer.json() == {"result": "expired"}


async def test_a_refusal_does_not_repeat_what_was_posted(gmail: GmailGateway) -> None:
    answer = await gmail.ask(
        "POST",
        "/connections/gmail/finish",
        {"state": "s", "browser": "b", "code": "", "x": "marked"},
    )
    assert answer.status_code == 422
    assert "marked" not in answer.text


async def test_one_connection_at_a_time(gmail: GmailGateway) -> None:
    await gmail.connect()
    again = await gmail.ask("POST", "/connections/gmail/start")
    assert (again.status_code, again.json()) == (409, {"error": "already_connected"})


@pytest.mark.parametrize(
    ("claims", "status"),
    [
        ({"role": "reader"}, 403),
        ({"aud": "mcp-gateway", "agent": "legal"}, 401),
        ({"aud": "mcp-gateway-audit"}, 401),
        ({"policy_version": "another"}, 409),
    ],
    ids=["role", "tool-token", "audit-token", "policy"],
)
async def test_who_may_ask(gmail: GmailGateway, claims: dict[str, Any], status: int) -> None:
    for method, path in (
        ("GET", "/connections/gmail"),
        ("POST", "/connections/gmail/start"),
        ("DELETE", "/connections/gmail"),
        ("GET", "/confirmations/appr_1"),
    ):
        assert (await gmail.ask(method, path, **claims)).status_code == status, path


# --- Ending ------------------------------------------------------------------------


async def test_disconnecting_while_google_is_away(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    await gmail.connect()
    gmail.google.revoke_works = False
    # The user is then sent to Google's own page.
    assert (await gmail.ask("DELETE", "/connections/gmail")).json() == {"revoked": False}
    assert _rows(audit, "vendor_connections") == []


# --- Keys, restore, erasing, migrations ----------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO mcp_gateway.vendor_connections (id) VALUES ('x')",
        "DELETE FROM mcp_gateway.vendor_connections",
        "UPDATE mcp_gateway.vendor_connections SET user_id = 'x'",
        "SELECT * FROM mcp_gateway.connection_flows",
        "SELECT ciphertext FROM mcp_gateway.vendor_details",
    ],
)
async def test_what_the_call_path_cannot_do(audit: AuditDatabase, statement: str) -> None:
    engine = create_async_engine(audit.url())
    try:
        async with engine.connect() as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "missing",
    [
        "GOOGLE_CLIENT_ID",
        "GOOGLE_REDIRECT_URI",
        "GOOGLE_CLIENT_SECRET_FILE",
        "CONNECTION_KEYS_FILE",
    ],
)
def test_it_does_not_start_half_configured(tmp_path: Path, missing: str) -> None:
    settings = google_settings(tmp_path, "http://127.0.0.1:9", "http://127.0.0.1:9")
    settings[missing] = None if missing.endswith("FILE") else ""
    with pytest.raises(AuditConfigurationError, match=missing.removesuffix("_FILE")):
        create_app(GatewaySettings(**settings), policy=POLICY)
