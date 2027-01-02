"""The client of the gateway's send switches, against a fake gateway."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx2
import pytest

from adapters.clients.mcp.gateway_switches import GatewaySwitchesClient
from core.exceptions.mcp import SendSwitchesUnavailableError, SendSwitchNotFoundError

REASON = "Leaked key, incident 4711"
STATE = {
    "blocked_by_setting": True,
    "switches": [
        {
            "server": None,
            "tool": None,
            "blocked": True,
            "changed_at": "2026-12-30T10:00:00+00:00",
            "changed_by": "admin-1",
        }
    ],
    "running": 2,
}


class Tokens:
    async def issue_for_switches(self, *, user_id: str) -> str:
        if user_id != "admin-1":
            raise ValueError("no role")
        return "switches-token"


class Gateway:
    def __init__(self, status: int = 200, answer: Any = None) -> None:
        self.status, self.answer = status, answer
        self.requests: list[httpx2.Request] = []

    def client(self) -> GatewaySwitchesClient:
        def handler(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            if isinstance(self.answer, Exception):
                raise self.answer
            return httpx2.Response(self.status, json=self.answer)

        return GatewaySwitchesClient(
            base_url="http://gateway:8010",
            tokens=Tokens(),
            timeout_s=5,
            transport_factory=lambda: httpx2.MockTransport(handler),
        )


async def test_the_state_is_read() -> None:
    gateway = Gateway(answer=STATE)

    state = await gateway.client().state(admin_id="admin-1")

    assert (state.blocked_by_setting, state.running) == (True, 2)
    assert (state.switches[0].server, state.switches[0].blocked) == (None, True)
    (request,) = gateway.requests
    assert (request.method, str(request.url)) == ("GET", "http://gateway:8010/send-switches")
    assert request.headers["authorization"] == "Bearer switches-token"


async def test_a_change_is_asked_for_once() -> None:
    gateway = Gateway(answer=STATE)

    await gateway.client().change(
        server="mail", tool=None, blocked=True, reason=REASON, admin_id="admin-1"
    )

    (request,) = gateway.requests
    assert request.method == "POST"
    assert json.loads(request.content) == {
        "server": "mail",
        "tool": None,
        "blocked": True,
        "reason": REASON,
    }


async def test_an_unknown_server_or_tool_is_not_found() -> None:
    with pytest.raises(SendSwitchNotFoundError):
        await (
            Gateway(404, {"error": "switch_not_found"})
            .client()
            .change(server="x", tool=None, blocked=True, reason=REASON, admin_id="admin-1")
        )


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        (401, {"error": "unauthenticated"}),
        (403, {"error": "not_authorized"}),
        (409, {"error": "policy_version_mismatch"}),
        (503, {"error": "switches_unavailable"}),
        (200, {"unexpected": REASON}),
        (200, httpx2.ReadTimeout(REASON)),
    ],
)
async def test_any_other_answer_leaves_a_change_open_and_is_not_repeated(
    status: int, answer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    gateway = Gateway(status, answer)
    with (
        caplog.at_level(logging.DEBUG),
        pytest.raises(SendSwitchesUnavailableError, match="may have been made") as caught,
    ):
        await gateway.client().change(
            server=None, tool=None, blocked=True, reason=REASON, admin_id="admin-1"
        )
    assert caught.value.status_code == 503
    assert len(gateway.requests) == 1
    logged = caplog.text + " ".join(str(vars(record)) for record in caplog.records)
    assert "send_switches" in logged
    assert REASON not in logged


async def test_an_admin_without_a_role_changes_nothing() -> None:
    gateway = Gateway(answer=STATE)
    with pytest.raises(SendSwitchesUnavailableError):
        await gateway.client().change(
            server=None, tool=None, blocked=False, reason=REASON, admin_id="deleted"
        )
    assert gateway.requests == []
