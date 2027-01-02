"""What becomes of emails when the user's Gmail connection ends or its key changes."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from google_fake import (
    CLIENT_SECRET,
    GmailGateway,
    Google,
    google_settings,
    running_gmail,
)
from harness import AuditDatabase
from juris_crypto import new_key_line
from sqlalchemy.ext.asyncio import create_async_engine

from mcp_gateway.connections.upkeep import clean_up, details_overdue

ASKED = ("needs_confirmation", "needs_confirmation")
TABLES = ("vendor_connections", "connection_flows", "open_questions", "vendor_details")
BEFORE_GMAIL = "db391a9c1345"


@pytest.fixture
async def gmail(tmp_path: Path) -> AsyncIterator[GmailGateway]:
    async with running_gmail(tmp_path) as running:
        yield running


def _rows(audit: AuditDatabase, table: str) -> list[dict[str, Any]]:
    return audit.rows(f"SELECT * FROM {{s}}.{table}")


def _states(audit: AuditDatabase) -> list[str]:
    rows = audit.rows("SELECT state FROM {s}.approval_uses ORDER BY claimed_at")
    return [row["state"] for row in rows]


async def _shown(gmail: GmailGateway, **claims: Any) -> Any:
    return (await gmail.ask("GET", "/connections/gmail", **claims)).json()["connection"]


async def test_disconnecting_deletes_everything_and_tells_google(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    connection = await gmail.connect()
    gmail.google.first = ["lose"]
    assert (await gmail.send(gmail.approval(connection)))[0] == "unknown"
    waiting = gmail.approval(connection)
    assert await gmail.send(waiting) == ASKED

    answer = await gmail.ask("DELETE", "/connections/gmail")

    assert answer.json() == {"revoked": True}
    assert len(gmail.google.revoked) == 1
    assert [_rows(audit, table) for table in TABLES] == [[], [], [], []]
    assert (await gmail.answer(waiting))[0] == "not_sent"
    # What may have gone out stays so; what waited was never sent.
    assert _states(audit) == ["open", "released"]
    assert await gmail.send(gmail.approval(connection)) == ("not_sent", "connection_ended")
    # The one whose answer was lost.
    assert len(gmail.google.emails) == 1


async def test_disconnecting_during_a_send(gmail: GmailGateway, audit: AuditDatabase) -> None:
    """The call is out: it finishes, and its question is no longer kept."""

    approval = gmail.approval(await gmail.connect())
    gmail.google.hold = asyncio.Event()
    sending = asyncio.create_task(gmail.send(approval))
    async with asyncio.timeout(20):
        while "tools/call" not in gmail.google.requests:
            await asyncio.sleep(0.02)
    assert (await gmail.ask("DELETE", "/connections/gmail")).json() == {"revoked": True}
    gmail.google.hold.set()

    assert await sending == ("not_sent", "connection_ended")
    assert [_rows(audit, table) for table in TABLES] == [[], [], [], []]
    assert gmail.google.emails == []


async def test_a_new_connection_does_not_send_what_was_approved_for_the_old(
    gmail: GmailGateway,
) -> None:
    old = await gmail.connect()
    waiting, approved = gmail.approval(old), gmail.approval(old)
    assert await gmail.send(waiting) == ASKED
    await gmail.ask("DELETE", "/connections/gmail")
    new = await gmail.connect()

    # The same address, and still another connection.
    assert (new["address"], new["account"]) == (old["address"], old["account"])
    assert new["id"] != old["id"]
    assert await gmail.send(approved) == ("not_sent", "connection_changed")
    assert (await gmail.send(waiting))[0] == "not_sent"
    assert (await gmail.answer(waiting))[0] == "not_sent"
    assert gmail.google.emails == []


async def test_a_connection_that_google_ended(gmail: GmailGateway, audit: AuditDatabase) -> None:
    connection = await gmail.connect()
    waiting = gmail.approval(connection)
    assert await gmail.send(waiting) == ASKED
    gmail.google.forget_tokens()

    assert await gmail.answer(waiting) == ("not_sent", "connection_ended")
    shown = await _shown(gmail)
    assert shown["active"] is False
    (row,) = _rows(audit, "vendor_connections")
    assert row["ciphertext"] is None
    assert _rows(audit, "open_questions") == []
    assert gmail.google.emails == []
    # Connecting again replaces it.
    assert (await gmail.connect())["active"] is True
    assert len(_rows(audit, "vendor_connections")) == 1


@pytest.mark.parametrize(
    ("status", "body", "alert"),
    [
        (500, {}, False),
        (400, {"error": "invalid_request"}, False),
        (401, {"error": "invalid_client"}, True),
    ],
    ids=["down", "other", "our-secret"],
)
async def test_only_invalid_grant_ends_a_connection(
    gmail: GmailGateway,
    audit: AuditDatabase,
    caplog: pytest.LogCaptureFixture,
    status: int,
    body: dict[str, str],
    alert: bool,
) -> None:
    approval = gmail.approval(await gmail.connect())
    gmail.google.token_error = (status, body)
    assert await gmail.send(approval) == ("not_sent", "connection_unavailable")
    if alert:
        assert any(record.levelno >= logging.ERROR for record in caplog.records)
    assert (await _shown(gmail))["active"] is True

    gmail.google.token_error = None
    assert await gmail.send(approval) == ASKED


async def test_refreshes_at_once_do_not_disturb_each_other(gmail: GmailGateway) -> None:
    connection = await gmail.connect()
    outcomes = await asyncio.gather(*(gmail.send(gmail.approval(connection)) for _ in range(5)))
    assert outcomes == [ASKED] * 5
    assert (await _shown(gmail))["active"] is True


def _command(tmp_path: Path, *arguments: str) -> tuple[int, str]:
    settings = google_settings(tmp_path, "http://127.0.0.1:9", "http://127.0.0.1:9")
    result = subprocess.run(
        [sys.executable, "-m", "mcp_gateway.connections", *arguments],
        env={"PYTHONPATH": ":".join(sys.path)}
        | {f"MCP_GATEWAY_{name}": str(value) for name, value in settings.items()},
        capture_output=True,
        text=True,
    )
    assert CLIENT_SECRET not in result.stdout + result.stderr
    return result.returncode, result.stdout + result.stderr


async def test_after_a_restore_every_connection_is_deleted(
    gmail: GmailGateway, audit: AuditDatabase, tmp_path: Path
) -> None:
    waiting = gmail.approval(await gmail.connect())
    assert await gmail.send(waiting) == ASKED

    code, said = _command(tmp_path, "forget-all")
    assert code == 0, said
    assert len(_rows(audit, "vendor_connections")) == 1

    code, said = _command(tmp_path, "forget-all", "--confirm")
    assert code == 0, said
    assert [_rows(audit, table) for table in TABLES] == [[], [], [], []]
    # It may have been allowed after the backup was made.
    assert _states(audit) == ["open"]
    assert (await gmail.send(waiting))[0] == "not_sent"


async def test_changing_the_connection_key(tmp_path: Path, audit: AuditDatabase) -> None:
    google = Google()
    keys = tmp_path / "connection-keys"
    async with running_gmail(tmp_path, google) as gmail:
        waiting = gmail.approval(await gmail.connect())
        assert await gmail.send(waiting) == ASKED
    old = keys.read_text()
    new = new_key_line("connection-2")
    keys.write_text(f"{new}\n{old}")
    assert _command(tmp_path, "check-keys")[0] == 0
    code, said = _command(tmp_path, "rotate-keys")
    assert code == 0, said

    keys.write_text(new + "\n")
    assert _command(tmp_path, "check-keys")[0] == 0
    async with running_gmail(tmp_path, google) as gmail:
        assert (await gmail.answer(waiting))[0] == "sent"

    keys.write_text(new_key_line("connection-3") + "\n")
    assert _command(tmp_path, "check-keys")[0] == 1


@pytest.mark.parametrize(
    ("days", "left", "overdue"), [(20, 1, False), (22, 0, False), (24, 0, True)]
)
async def test_googles_details_are_erased_after_21_days(
    gmail: GmailGateway, audit: AuditDatabase, days: int, left: int, overdue: bool
) -> None:
    gmail.google.first = ["lose"]
    await gmail.send(gmail.approval(await gmail.connect()))
    assert len(_rows(audit, "vendor_details")) == 1
    audit.server.sql(
        f"UPDATE mcp_gateway.vendor_details SET created_at = now() - interval '{days} days'",
        database=audit.name,
    )
    engine = create_async_engine(audit.url("mcp_gateway_operator"))
    try:
        assert await details_overdue(engine) is overdue
        await clean_up(engine)
    finally:
        await engine.dispose()
    assert len(_rows(audit, "vendor_details")) == left


async def test_a_downgrade_keeps_no_connection_and_forgets_no_send(
    gmail: GmailGateway, audit: AuditDatabase
) -> None:
    connection = await gmail.connect()
    waiting, unknown = gmail.approval(connection), gmail.approval(connection)
    assert await gmail.send(unknown) == ASKED
    gmail.google.second = ["lose"]
    assert (await gmail.answer(unknown))[0] == "unknown"
    assert await gmail.send(waiting) == ASKED

    with pytest.raises(RuntimeError, match="connection"):
        audit.server.alembic(audit.name, "downgrade", BEFORE_GMAIL)
    await gmail.ask("DELETE", "/connections/gmail")
    audit.server.alembic(audit.name, "downgrade", BEFORE_GMAIL)
    assert _states(audit) == ["open", "released"]
    audit.server.alembic(audit.name, "upgrade", "head")
    audit.server.alembic(audit.name, "check")
    assert _states(audit) == ["open", "released"]
