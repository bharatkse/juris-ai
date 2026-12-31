"""The client of the gateway's audit, against a fake gateway."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest

from adapters.clients.mcp.gateway_audit import GatewayAuditClient
from core.dto.clients.mcp_audit import AuditedCallFilter
from core.exceptions.mcp import MCPAuditUnavailableError, MCPCallNotFoundError

CALL = {
    "call_id": "c1",
    "received_at": "2026-12-30T10:00:00+00:00",
    "finished_at": None,
    "user_id": "user-1",
    "role": "member",
    "agent": "legal",
    "server": "sandbox-messaging",
    "tool": "send_message",
    "outcome": "unfinished",
    "reason": None,
    "rule": None,
    "latency_ms": None,
    "content": "kept",
}
SECRET = "ann@example.com"


class Tokens:
    async def issue_for_audit(self, *, user_id: str) -> str:
        if user_id != "admin-1":
            raise ValueError("no role")
        return "audit-token"


class Gateway:
    def __init__(self, status: int = 200, answer: Any = None) -> None:
        self.status, self.answer = status, answer
        self.requests: list[httpx2.Request] = []

    def client(self) -> GatewayAuditClient:
        def handler(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            if isinstance(self.answer, Exception):
                raise self.answer
            return httpx2.Response(self.status, json=self.answer)

        return GatewayAuditClient(
            base_url="http://gateway:8010",
            tokens=Tokens(),
            timeout_s=5,
            transport_factory=lambda: httpx2.MockTransport(handler),
        )


async def test_a_list_sends_only_the_filters_given() -> None:
    gateway = Gateway(answer={"items": [CALL], "total": 7})

    page = await gateway.client().list_calls(
        AuditedCallFilter(tool="send_message", since=datetime(2026, 12, 1, tzinfo=UTC)),
        admin_id="admin-1",
        offset=5,
        limit=1,
    )

    assert (page.total, page.items[0].call_id, page.items[0].finished_at) == (7, "c1", None)
    (request,) = gateway.requests
    assert request.method == "GET"
    assert request.url.path == "/audit/calls"
    assert dict(request.url.params) == {
        "offset": "5",
        "limit": "1",
        "tool": "send_message",
        "since": "2026-12-01T00:00:00+00:00",
    }
    assert request.headers["authorization"] == "Bearer audit-token"


async def test_a_search_puts_nothing_in_the_address() -> None:
    gateway = Gateway(answer={"items": [], "total": 0})

    await gateway.client().search_calls(
        recipient=SECRET, reason="Complaint 4711", admin_id="admin-1", offset=0, limit=20
    )

    (request,) = gateway.requests
    assert str(request.url) == "http://gateway:8010/audit/calls/search"
    assert json.loads(request.content) == {
        "recipient": SECRET,
        "reason": "Complaint 4711",
        "offset": 0,
        "limit": 20,
    }


async def test_an_opened_call_keeps_what_was_sent() -> None:
    answer = {
        **CALL,
        "request": {"arguments": {"to": SECRET, "cc": None}},
        "result": None,
        "opened": [{"user_id": "admin-1", "at": "2026-12-30T11:00:00+00:00"}],
    }
    gateway = Gateway(answer=answer)

    call = await gateway.client().open_call("../c1", reason="Complaint 4711", admin_id="admin-1")

    assert call.request == {"arguments": {"to": SECRET, "cc": None}}
    assert call.opened[0].user_id == "admin-1"
    # An ID can't lead to another address.
    assert gateway.requests[0].url.raw_path == b"/audit/calls/..%2Fc1/open"


async def test_an_unknown_call_is_not_found() -> None:
    with pytest.raises(MCPCallNotFoundError):
        await (
            Gateway(404, {"error": "call_not_found"})
            .client()
            .open_call("c1", reason="Complaint 4711", admin_id="admin-1")
        )


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        (401, {"error": "unauthenticated"}),
        (403, {"error": "not_authorized"}),
        (409, {"error": "policy_version_mismatch"}),
        (503, {"error": "audit_unavailable"}),
        (307, {}),
        (200, {"unexpected": SECRET}),
        (200, httpx2.ConnectError(SECRET)),
        (200, httpx2.ReadTimeout(SECRET)),
    ],
)
async def test_any_other_answer_is_unavailable_and_shows_no_content(
    status: int, answer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG), pytest.raises(MCPAuditUnavailableError) as caught:
        await (
            Gateway(status, answer)
            .client()
            .open_call("c1", reason="Complaint 4711", admin_id="admin-1")
        )

    assert (caught.value.status_code, caught.value.__cause__) == (503, None)
    logged = caplog.text + " ".join(str(vars(record)) for record in caplog.records)
    assert "mcp_audit_read" in logged
    assert SECRET not in logged
    assert "Complaint" not in logged


async def test_an_admin_without_a_role_asks_nothing() -> None:
    gateway = Gateway(answer={"items": [], "total": 0})
    with pytest.raises(MCPAuditUnavailableError):
        await gateway.client().list_calls(
            AuditedCallFilter(), admin_id="deleted", offset=0, limit=1
        )
    assert gateway.requests == []
