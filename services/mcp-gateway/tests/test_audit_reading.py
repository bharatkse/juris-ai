"""The audit for people: who may list, search and open calls, and that it shows."""

from __future__ import annotations

import io
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from harness import AUDIENCE, AuditDatabase, Gateway, approval_of, running_gateway
from mcp import MCPError
from test_audit_failures import _no_database, _until

from mcp_gateway.main import configure_logging

AUDIT = f"{AUDIENCE}-audit"
REASON = "Complaint 4711, asked by the user"


async def _ask(
    gateway: Gateway, method: str, path: str, *, token: str | None = None, **request: Any
) -> httpx2.Response:
    token = token or gateway.signer.token(aud=AUDIT, role="admin", agent=None, sub="admin-1")
    async with httpx2.AsyncClient() as client:
        return await client.request(
            method,
            f"{gateway.origin}/audit/calls{path}",
            headers={"Authorization": f"Bearer {token}"},
            **request,
        )


async def _call(gateway: Gateway, tool: str = "send", text: str = "hello") -> None:
    async with gateway.client(approval=approval_of({"text": text})) as client:
        try:
            await client.call_tool(tool, {"text": text})
        except MCPError:
            pass


async def _ids(gateway: Gateway, **query: Any) -> list[str]:
    body = (await _ask(gateway, "GET", "", params=query)).json()
    return [item["call_id"] for item in body["items"]]


async def test_calls_are_listed_newest_first_without_content(gateway: Gateway) -> None:
    for tool in ("lookup", "send", "nonsense"):
        await _call(gateway, tool)

    response = await _ask(gateway, "GET", "")

    body = response.json()
    assert body["total"] == 3
    assert [(item["tool"], item["outcome"], item["content"]) for item in body["items"]] == [
        (None, "not_sent", "kept"),
        ("send", "completed", "kept"),
        ("lookup", "completed", "kept"),
    ]
    assert body["items"][1]["user_id"] == "user-1"
    assert "hello" not in response.text
    assert "nonsense" not in response.text


async def test_the_list_can_be_narrowed_and_paged(gateway: Gateway) -> None:
    for tool in ("lookup", "send", "nonsense"):
        await _call(gateway, tool)
    everything = await _ids(gateway)
    now = datetime.now(UTC)

    assert await _ids(gateway, tool="send") == [everything[1]]
    assert await _ids(gateway, server="test-server", outcome="not_sent") == [everything[0]]
    assert await _ids(gateway, outcome="unfinished") == []
    assert await _ids(gateway, user_id="someone-else") == []
    assert await _ids(gateway, since=(now - timedelta(minutes=5)).isoformat()) == everything
    assert await _ids(gateway, until=(now - timedelta(minutes=5)).isoformat()) == []
    assert await _ids(gateway, offset=1, limit=1) == [everything[1]]


async def test_opening_a_call_is_recorded_first_with_its_reason(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _call(gateway)
    (call_id,) = await _ids(gateway)

    for _ in range(2):
        response = await _ask(gateway, "POST", f"/{call_id}/open", json={"reason": REASON})

    call = response.json()
    assert call["request"]["arguments"] == {"text": "hello"}
    assert "send: hello" in str(call["result"])
    assert [entry["user_id"] for entry in call["opened"]] == ["admin-1", "admin-1"]
    opened = [row for row in audit.records() if row["kind"] == "read"]
    assert len(opened) == 2
    assert opened[0]["id"].startswith(f"{call_id}.read.")
    assert (opened[0]["user_id"], opened[0]["role"]) == ("admin-1", "admin")
    # The reason can name people too.
    assert REASON not in str(opened[0])
    assert audit.open(opened[0]) == {"reason": REASON}
    assert audit.broken_at() is None
    # It is no call.
    assert await _ids(gateway) == [call_id]


@pytest.fixture
def log_output(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    """The gateway's own logging setup, at DEBUG, into a buffer."""

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    stream = io.StringIO()
    monkeypatch.setattr("sys.stdout", stream)
    configure_logging("DEBUG")
    yield stream
    root.handlers[:] = handlers
    root.setLevel(level)


async def test_searching_by_recipient_is_recorded(
    tmp_path: Path, audit: AuditDatabase, log_output: io.StringIO
) -> None:
    async with running_gateway(tmp_path) as gateway:
        await _call(gateway, text="Ann <ann@example.com>")
        await _call(gateway, text="bob@example.com")
        body = {"recipient": " ANN@example.com", "reason": REASON}

        found = (await _ask(gateway, "POST", "/search", json=body)).json()

        assert found["total"] == len(found["items"]) == 1
        (searched,) = (row for row in audit.records() if row["kind"] == "search")
        assert audit.open(searched) == {"recipient": "ANN@example.com", "reason": REASON}
        # The one found is Ann's.
        call_id = found["items"][0]["call_id"]
        call = (await _ask(gateway, "POST", f"/{call_id}/open", json={"reason": REASON})).json()
        assert "ann@example.com" in call["request"]["arguments"]["text"]
    logs = log_output.getvalue()
    assert "audit_call_opened" in logs
    assert "ann@example.com" not in logs.lower()
    assert REASON not in logs


@pytest.mark.parametrize("body", [{}, {"reason": ""}, {"reason": "  short  "}, {"reason": 5}])
async def test_no_reason_no_content(
    gateway: Gateway, audit: AuditDatabase, body: dict[str, Any]
) -> None:
    await _call(gateway)
    (call_id,) = await _ids(gateway)

    opened = await _ask(gateway, "POST", f"/{call_id}/open", json=body)
    searched = await _ask(gateway, "POST", "/search", json={"recipient": "a@b.c", **body})

    assert [response.status_code for response in (opened, searched)] == [422, 422]
    assert opened.json() == {"error": "invalid_request"}
    assert len(audit.records()) == 2


async def test_a_reading_that_cant_be_recorded_isnt_done(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _call(gateway)
    (call_id,) = await _ids(gateway)
    # Reading still works, adding a record doesn't.
    audit.server.sql(
        "REVOKE INSERT ON mcp_gateway.audit_records FROM mcp_gateway_operator",
        database=audit.name,
    )

    opened = await _ask(gateway, "POST", f"/{call_id}/open", json={"reason": REASON})
    searched = await _ask(gateway, "POST", "/search", json={"recipient": "a@b.c", "reason": REASON})

    for response in (opened, searched):
        assert (response.status_code, response.json()) == (503, {"error": "audit_unavailable"})


async def test_without_the_database_the_audit_is_unavailable(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _until(gateway, "ok")
    with _no_database(audit):
        response = await _ask(gateway, "GET", "")
    assert (response.status_code, response.json()) == (503, {"error": "audit_unavailable"})


@pytest.mark.parametrize(
    ("claims", "status", "error"),
    [
        # A tool call's token.
        ({"aud": AUDIENCE, "role": "admin"}, 401, "unauthenticated"),
        ({"role": "member"}, 403, "not_authorized"),
        ({"role": "no-such-role"}, 403, "not_authorized"),
        ({"policy_version": "other"}, 409, "policy_version_mismatch"),
        ({"exp": 1}, 401, "unauthenticated"),
    ],
)
async def test_only_who_may_read_the_audit_gets_in(
    gateway: Gateway, audit: AuditDatabase, claims: dict[str, Any], status: int, error: str
) -> None:
    await _call(gateway)
    (call_id,) = await _ids(gateway)
    token = gateway.signer.token(**{"aud": AUDIT, "role": "admin", "agent": None, **claims})

    for method, path, request in (
        ("GET", "", {}),
        ("POST", "/search", {"json": {"recipient": "a@b.c", "reason": REASON}}),
        ("POST", f"/{call_id}/open", {"json": {"reason": REASON}}),
    ):
        response = await _ask(gateway, method, path, token=token, **request)
        assert (response.status_code, response.json()) == (status, {"error": error})
    assert len(audit.records()) == 2


async def test_a_token_for_the_audit_calls_no_tool(gateway: Gateway) -> None:
    token = gateway.signer.token(aud=AUDIT, role="admin")
    async with httpx2.AsyncClient() as client:
        response = await client.post(
            f"{gateway.origin}/servers/test-server/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
    assert response.status_code == 401


async def test_erased_content_is_not_there_and_old_content_is_not_shown(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _call(gateway, text="ann@example.com")
    (call_id,) = await _ids(gateway)
    # As if the call had been made 31 days ago and erasing were stuck.
    audit.server.sql(
        "SET session_replication_role = replica; UPDATE mcp_gateway.audit_records"
        " SET received_at = received_at - interval '31 days'",
        database=audit.name,
    )

    body = {"recipient": "ann@example.com", "reason": REASON}
    assert (await _ask(gateway, "POST", "/search", json=body)).json()["total"] == 0
    call = (await _ask(gateway, "POST", f"/{call_id}/open", json={"reason": REASON})).json()
    assert (call["content"], call["request"], call["result"]) == ("erased", None, None)
    assert (call["tool"], call["outcome"]) == ("send", "completed")


async def test_an_unknown_call_is_not_found(gateway: Gateway, audit: AuditDatabase) -> None:
    response = await _ask(gateway, "POST", "/no-such-call/open", json={"reason": REASON})

    assert (response.status_code, response.json()) == (404, {"error": "call_not_found"})
    assert audit.records() == []
