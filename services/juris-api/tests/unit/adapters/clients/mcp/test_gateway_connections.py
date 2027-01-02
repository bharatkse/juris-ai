"""The client of the gateway's connections, against a fake gateway."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx2
import pytest

from adapters.clients.mcp.gateway_connections import GatewayConnectionsClient
from core.exceptions.mcp import (
    AlreadyConnectedError,
    ConnectionsUnavailableError,
    IntegrationNotAvailableError,
)

ADDRESS = "asha@example.org"
USER = "user_1"


class Tokens:
    async def issue_for_connections(self, *, user_id: str) -> str:
        if user_id != USER:
            raise ValueError("no role")
        return "connections-token"


class Gateway:
    def __init__(self, answer: Any, status: int = 200) -> None:
        self.status, self.answer = status, answer
        self.requests: list[httpx2.Request] = []

    def client(self) -> GatewayConnectionsClient:
        def handler(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            if isinstance(self.answer, Exception):
                raise self.answer
            return httpx2.Response(self.status, json=self.answer)

        return GatewayConnectionsClient(
            base_url="http://gateway:8010",
            tokens=Tokens(),
            timeout_s=5,
            send_timeout_s=5,
            transport_factory=lambda: httpx2.MockTransport(handler),
        )


async def test_the_connection_is_read_for_its_user() -> None:
    gateway = Gateway(
        {
            "integration": "gmail",
            "available": True,
            "server": "google-gmail",
            "connection": {
                "id": "c1",
                "active": True,
                "address": ADDRESS,
                "account": "hash",
                "connected_at": "2027-01-01T10:00:00+00:00",
            },
        }
    )

    found = (await gateway.client().status("gmail", user_id=USER)).connection

    assert found is not None and found.sender is not None
    assert (found.address, found.sender.connection, found.sender.account) == (
        ADDRESS,
        "c1",
        "hash",
    )
    (request,) = gateway.requests
    assert request.headers["authorization"] == "Bearer connections-token"
    assert request.url.path == "/connections/gmail"


async def test_every_integration_is_listed() -> None:
    gateway = Gateway(
        {
            "integrations": [
                {"integration": "gmail", "available": True, "server": "google-gmail"},
                {"integration": "notes", "available": False, "connection": None},
            ]
        }
    )
    found = await gateway.client().all(user_id=USER)
    assert [(one.integration, one.available) for one in found] == [
        ("gmail", True),
        ("notes", False),
    ]


async def test_a_name_cannot_lead_to_another_address() -> None:
    gateway = Gateway({"revoked": True})
    await gateway.client().disconnect("../send-switches?x=", user_id=USER)
    (request,) = gateway.requests
    assert request.url.raw_path == b"/connections/..%2Fsend-switches%3Fx%3D"


async def test_an_answer_is_passed_on_once() -> None:
    gateway = Gateway({"outcome": "sent", "reason": "ok"})

    answered = await gateway.client().answer(approval_id="appr_1", user_id=USER, allow=True)

    assert answered.outcome == "sent"
    (request,) = gateway.requests
    assert (request.method, request.url.path) == ("POST", "/confirmations/appr_1")
    assert json.loads(request.content) == {"allow": True}


@pytest.mark.parametrize(
    ("error", "reached"),
    [
        (httpx2.ConnectError("refused"), False),
        (httpx2.ConnectTimeout("slow"), False),
        # The gateway may have sent the email.
        (httpx2.ReadTimeout("slow"), True),
        (httpx2.RemoteProtocolError("closed"), True),
        (["not", "an", "answer"], True),
    ],
)
async def test_a_lost_answer_says_whether_the_gateway_had_it(error: Any, reached: bool) -> None:
    gateway = Gateway(error)

    with pytest.raises(ConnectionsUnavailableError) as lost:
        await gateway.client().answer(approval_id="appr_1", user_id=USER, allow=True)

    assert lost.value.reached is reached
    assert len(gateway.requests) == 1


async def test_without_a_role_nothing_is_asked() -> None:
    gateway = Gateway({})
    with pytest.raises(ConnectionsUnavailableError) as refused:
        await gateway.client().status("gmail", user_id="user_2")
    assert refused.value.reached is False
    assert gateway.requests == []


@pytest.mark.parametrize(
    ("status", "answer", "error"),
    [
        (404, {}, IntegrationNotAvailableError),
        (409, {"error": "already_connected"}, AlreadyConnectedError),
        (409, {"error": "other"}, ConnectionsUnavailableError),
        (401, {}, ConnectionsUnavailableError),
        (503, {}, ConnectionsUnavailableError),
    ],
)
async def test_refusals(status: int, answer: Any, error: type[Exception]) -> None:
    with pytest.raises(error):
        await Gateway(answer, status).client().start("gmail", user_id=USER)


@pytest.mark.parametrize("status", [200, 500])
async def test_nothing_of_an_answer_is_logged(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ConnectionsUnavailableError) as failed:
        await Gateway({"connection": ADDRESS}, status).client().status("gmail", user_id=USER)
    for text in (caplog.text, str(failed.value)):
        assert ADDRESS not in text and "connections-token" not in text
