"""
GatewayMCPClient: what it sends, and how it tells "refused" from "sent, but
nobody knows what happened". The gateway is an httpx2 mock transport here; the
real one is in tests/e2e/test_mcp_gateway.py.
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest
from juris_crypto import arguments_hash

from adapters.clients.mcp import gateway_client
from adapters.clients.mcp.gateway_client import GatewayMCPClient, ReadToolNames
from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.security.gateway_token import ApprovalClaim
from core.dto.clients.mcp import MCPCallOutcome, MCPServerConfig, MCPTransport
from core.enums import NotSentReasonEnum
from core.exceptions.mcp import MCPConnectionError, MCPOutcomeUnknownError, MCPToolCallError
from core.request_context import RequestContext, acting_agent, bind_request_context
from wiring import mcp_gateway

Handler = Callable[[httpx2.Request], httpx2.Response]


class Tokens:
    def __init__(self) -> None:
        self.issued: list[str] = []
        self.approvals: list[ApprovalClaim | None] = []

    async def issue(
        self, *, user_id: str, agent: str, approval: ApprovalClaim | None = None
    ) -> str:
        if user_id == "deleted-user":
            raise ValueError("no role")
        self.approvals.append(approval)
        self.issued.append(f"secret-token-{len(self.issued) + 1}-for-{user_id}-{agent}")
        return self.issued[-1]


@pytest.fixture(autouse=True)
def signed_in() -> Iterator[RequestContext]:
    with bind_request_context() as context, acting_agent("legal"):
        context.user_id = "user-1"
        yield context


def _reply(request: httpx2.Request, **body: Any) -> httpx2.Response:
    return httpx2.Response(
        200, json={"jsonrpc": "2.0", "id": json.loads(request.content)["id"], **body}
    )


def _ok(request: httpx2.Request) -> httpx2.Response:
    return _reply(
        request,
        result={
            "resultType": "complete",
            "content": [{"type": "text", "text": "sent"}],
            "isError": False,
        },
    )


def _error(outcome: str | None, reason: str = "a_reason") -> Handler:
    data = {"data": {"outcome": outcome, "reason": reason}} if outcome else {}
    return lambda request: _reply(request, error={"code": -32010, "message": "no", **data})


def _refused(status: int, reason: str | None = None) -> Handler:
    headers = {"mcp-gateway-outcome": "not_sent"}
    if reason is not None:
        headers["mcp-gateway-refused"] = reason
    return lambda request: httpx2.Response(status, headers=headers)


def _tool_list(request: httpx2.Request, access: dict[str, str]) -> httpx2.Response:
    return _reply(
        request,
        result={
            "resultType": "complete",
            "ttlMs": 0,
            "cacheScope": "private",
            "tools": [
                {
                    "name": name,
                    "inputSchema": {"type": "object"},
                    "_meta": {"juris-ai/access": kind},
                }
                for name, kind in access.items()
            ],
        },
    )


def _raises(error: type[Exception]) -> Handler:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise error("quoted arguments: hello")

    return handler


class Gateway:
    """
    Answers each tools/call with the handler. ``access`` is its tool list;
    None: the list was already fetched, and says nothing.
    """

    def __init__(self, handler: Handler, *, access: dict[str, str] | None = None) -> None:
        self.access = access
        self.read_tools = ReadToolNames()
        if access is None:
            self.read_tools.replace(frozenset())
        self.requests: list[httpx2.Request] = []
        self.tokens = Tokens()
        self._handler = handler

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.access is not None and request.headers["mcp-method"] == "tools/list":
            return _tool_list(request, self.access)
        self.requests.append(request)
        return self._handler(request)

    def client(self) -> GatewayMCPClient:
        return GatewayMCPClient(
            server_name="gmail",
            gateway_server="sandbox-messaging",
            url="http://gateway/servers/sandbox-messaging/mcp",
            tokens=self.tokens,
            timeout_s=2,
            read_tools=self.read_tools,
            transport_factory=lambda: httpx2.MockTransport(self._handle),
        )


async def test_a_call_is_one_2026_07_28_request() -> None:
    gateway = Gateway(_ok)

    result = await gateway.client().call_tool(name="send_message", arguments={"text": "hello"})

    assert result.as_text() == "sent"
    assert result.server_name == "gmail"
    # One request: no probe, no handshake, no listing afterwards.
    (request,) = gateway.requests
    assert request.headers["mcp-protocol-version"] == "2026-07-28"
    assert request.headers["mcp-method"] == "tools/call"
    assert request.headers["mcp-name"] == "send_message"


async def test_an_older_gateway_gets_no_fallback() -> None:
    gateway = Gateway(lambda request: httpx2.Response(400, json={"error": "old server"}))

    with pytest.raises(MCPOutcomeUnknownError):
        await gateway.client().call_tool(name="send_message", arguments={})

    assert [json.loads(request.content)["method"] for request in gateway.requests] == ["tools/call"]


async def test_each_call_has_its_own_token_for_the_current_user_and_agent(
    signed_in: RequestContext,
) -> None:
    gateway = Gateway(_ok)
    client = gateway.client()

    await client.call_tool(name="send_message", arguments={})
    signed_in.user_id = "user-2"
    with acting_agent("contract"):
        await client.call_tool(name="send_message", arguments={})

    assert [request.headers["authorization"] for request in gateway.requests] == [
        "Bearer secret-token-1-for-user-1-legal",
        "Bearer secret-token-2-for-user-2-contract",
    ]


async def test_the_token_of_a_send_names_exactly_what_was_approved() -> None:
    gateway = Gateway(_ok, access={"send_message": "write"})
    arguments = {"to": "a@example.org", "body": "é"}

    await gateway.client().call_tool(name="send_message", arguments=arguments, approval_id="appr_1")

    # Not the token that asked for the tool list.
    assert gateway.tokens.approvals == [
        None,
        ApprovalClaim(
            id="appr_1",
            server="sandbox-messaging",
            tool="send_message",
            arguments_hash=arguments_hash(arguments),
        ),
    ]


@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (_error("not_sent", "approval_missing"), NotSentReasonEnum.APPROVAL_MISSING),
        (_error("not_sent", "approval_mismatch"), NotSentReasonEnum.APPROVAL_MISMATCH),
        (_error("not_sent", "approval_unavailable"), NotSentReasonEnum.APPROVAL_UNAVAILABLE),
        (_error("not_sent", "audit_unavailable"), NotSentReasonEnum.APPROVAL_UNAVAILABLE),
        (_error("not_sent", "sends_blocked"), NotSentReasonEnum.SENDS_BLOCKED),
        (_refused(401, "unauthenticated"), NotSentReasonEnum.APPROVAL_TOKEN_REFUSED),
        # Of no use to the user, or not one of ours.
        (_error("not_sent", "tool_quarantined"), None),
        (_error("not_sent", "to: a@example.org"), None),
        # Something was sent, whatever the reason says.
        (_error("failed", "approval_missing"), None),
    ],
)
async def test_why_a_message_was_held_back(
    handler: Handler, reason: NotSentReasonEnum | None
) -> None:
    with pytest.raises(MCPToolCallError) as error:
        await (
            Gateway(handler)
            .client()
            .call_tool(name="send_message", arguments={}, approval_id="appr_1")
        )
    assert error.value.reason is reason


async def test_a_used_approval_is_an_unknown_outcome() -> None:
    gateway = Gateway(_error("unknown", "approval_used"))
    with pytest.raises(MCPOutcomeUnknownError):
        await gateway.client().call_tool(name="send_message", arguments={}, approval_id="appr_1")


async def test_without_a_user_nothing_is_sent(signed_in: RequestContext) -> None:
    gateway = Gateway(_ok)
    signed_in.user_id = None

    with pytest.raises(MCPToolCallError, match="no signed-in user"):
        await gateway.client().call_tool(name="send_message", arguments={})
    with pytest.raises(MCPToolCallError, match="no signed-in user"):
        await gateway.client().list_tools()

    assert gateway.requests == []
    assert gateway.tokens.issued == []


async def test_without_an_agent_or_a_role_nothing_is_sent(signed_in: RequestContext) -> None:
    gateway = Gateway(_ok)

    with acting_agent(""), pytest.raises(MCPToolCallError) as no_agent:
        await gateway.client().call_tool(name="send_message", arguments={})
    signed_in.user_id = "deleted-user"
    with pytest.raises(MCPToolCallError) as no_role:
        await gateway.client().call_tool(name="send_message", arguments={})

    assert no_agent.value.outcome is no_role.value.outcome is MCPCallOutcome.NOT_SENT
    assert gateway.requests == []


@pytest.mark.parametrize(
    ("handler", "outcome"),
    [
        (_error("not_sent", "tool_quarantined"), MCPCallOutcome.NOT_SENT),
        (_refused(401), MCPCallOutcome.NOT_SENT),
        (_refused(403), MCPCallOutcome.NOT_SENT),
        (_refused(503), MCPCallOutcome.NOT_SENT),
        (_raises(httpx2.ConnectError), MCPCallOutcome.NOT_SENT),
        (_raises(httpx2.ConnectTimeout), MCPCallOutcome.NOT_SENT),
        (_error("failed", "upstream_timeout"), MCPCallOutcome.FAILED),
        (_error("failed", "a_reason_added_later"), MCPCallOutcome.FAILED),
    ],
    ids=[
        "hash_mismatch",
        "http_401",
        "http_403",
        "http_503",
        "connection_refused",
        "connect_timeout",
        "read_out_of_retries",
        "new_reason",
    ],
)
async def test_not_sent_and_failed_are_ordinary_failures(
    handler: Handler, outcome: MCPCallOutcome
) -> None:
    gateway = Gateway(handler)

    with pytest.raises(MCPToolCallError) as error:
        await gateway.client().call_tool(name="send_message", arguments={"text": "hello"})

    assert error.value.outcome is outcome
    assert len(gateway.requests) == 1


# No outcome from the gateway: the connection to it was lost, or something
# else answered in its place.
LOST = {
    "no_outcome": _error(None),
    "unknown_outcome": _error("something_new"),
    "http_500": lambda request: httpx2.Response(500),
    "http_502": lambda request: httpx2.Response(502),
    "http_429": lambda request: httpx2.Response(429),
    "empty_body": lambda request: httpx2.Response(200),
    "empty_json_body": lambda request: httpx2.Response(
        200, headers={"content-type": "application/json"}
    ),
    "malformed_json": lambda request: httpx2.Response(
        200, content=b"{not json", headers={"content-type": "application/json"}
    ),
    "stream_cut_off": lambda request: httpx2.Response(
        200, content=b'data: {"jsonrpc"', headers={"content-type": "text/event-stream"}
    ),
    "internal_error": lambda request: _reply(request, error={"code": -32603, "message": "no"}),
    "http_503_from_a_proxy": lambda request: httpx2.Response(503),
    "garbage": lambda request: httpx2.Response(200, text="not json"),
    "redirect": lambda request: httpx2.Response(307, headers={"location": "/elsewhere"}),
    "read_timeout": _raises(httpx2.ReadTimeout),
    "connection_dropped": _raises(httpx2.RemoteProtocolError),
}


@pytest.mark.parametrize("handler", LOST.values(), ids=LOST)
@pytest.mark.parametrize(
    "access",
    [{"send_message": "write"}, {"send_message": "other"}, {"another_tool": "read"}, {}, None],
    ids=["write", "unreadable_class", "not_listed", "empty_list", "no_list"],
)
async def test_lost_call_to_a_write_or_unclassified_tool_is_unknown(
    handler: Handler, access: dict[str, str] | None
) -> None:
    gateway = Gateway(handler, access=access)

    with pytest.raises(MCPOutcomeUnknownError):
        await gateway.client().call_tool(name="send_message", arguments={"text": "hello"})

    assert len(gateway.requests) == 1


@pytest.mark.parametrize("handler", LOST.values(), ids=LOST)
async def test_lost_call_to_a_read_is_failed(handler: Handler) -> None:
    gateway = Gateway(handler, access={"search_messages": "read"})

    with pytest.raises(MCPToolCallError) as error:
        await gateway.client().call_tool(name="search_messages", arguments={"query": "x"})

    assert error.value.outcome is MCPCallOutcome.FAILED
    assert len(gateway.requests) == 1


async def test_gateway_saying_unknown_wins_over_the_class() -> None:
    gateway = Gateway(_error("unknown", "outcome_unknown"), access={"tool": "read"})
    with pytest.raises(MCPOutcomeUnknownError):
        await gateway.client().call_tool(name="tool", arguments={})


async def test_a_failed_list_does_not_stop_the_call_and_counts_as_a_write() -> None:
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.headers["mcp-method"])
        raise httpx2.ReadTimeout("no answer")

    gateway = Gateway(handler)
    gateway.read_tools = ReadToolNames()

    with pytest.raises(MCPOutcomeUnknownError):
        await gateway.client().call_tool(name="search_messages", arguments={})
    assert calls == ["tools/list", "tools/call"]


async def test_classes_are_listed_once_and_expire() -> None:
    now = [0.0]
    gateway = Gateway(_ok, access={"search_messages": "read"})
    gateway.read_tools = ReadToolNames(clock=lambda: now[0])

    for _ in range(3):
        await gateway.client().call_tool(name="search_messages", arguments={})
    assert len(gateway.tokens.issued) == 4  # one list, three calls
    assert "search_messages" in gateway.read_tools

    now[0] = 301
    assert "search_messages" not in gateway.read_tools
    await gateway.client().call_tool(name="search_messages", arguments={})
    assert len(gateway.tokens.issued) == 6


async def test_listing_failure_is_a_connection_error() -> None:
    with pytest.raises(MCPConnectionError):
        await Gateway(_raises(httpx2.ReadTimeout)).client().list_tools()


@pytest.mark.parametrize("handler", [_ok, _error("unknown"), _raises(httpx2.ReadTimeout)])
async def test_no_token_or_argument_in_the_logs(
    handler: Handler, caplog: pytest.LogCaptureFixture
) -> None:
    gateway = Gateway(handler)
    with caplog.at_level(logging.DEBUG, logger="adapters"):
        try:
            await gateway.client().call_tool(name="send_message", arguments={"text": "hello"})
        except MCPOutcomeUnknownError:
            assert caplog.records
    assert "secret-token" not in caplog.text
    assert "hello" not in caplog.text


async def test_token_is_not_logged_by_the_libraries_either(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        await Gateway(_ok).client().call_tool(name="send_message", arguments={})
    assert "secret-token" not in caplog.text


# --- The registry -------------------------------------------------------------


def _direct(name: str) -> MCPServerConfig:
    return MCPServerConfig(
        name=name, transport=MCPTransport.STREAMABLE_HTTP, url=f"http://{name}/mcp"
    )


async def test_registry_sends_a_routed_server_through_the_gateway() -> None:
    gateway = Gateway(_ok)
    registry = MCPServerRegistry(
        servers={"slack": _direct("slack")},
        gateway_clients={"gmail": gateway.client},
        gateway_ready=lambda name: True,
    )

    await registry.call_tool(server_name="gmail", tool_name="send_message", arguments={})

    assert len(gateway.requests) == 1
    assert registry.supports(server_name="gmail")
    assert not isinstance(registry.client_for(server_name="slack"), GatewayMCPClient)


async def test_registry_refuses_a_routed_server_until_it_is_ready() -> None:
    gateway = Gateway(_ok)
    ready = False
    registry = MCPServerRegistry(
        servers={"slack": _direct("slack")},
        gateway_clients={"gmail": gateway.client},
        gateway_ready=lambda name: ready,
    )

    with pytest.raises(MCPToolCallError) as error:
        await registry.call_tool(server_name="gmail", tool_name="send_message", arguments={})
    assert error.value.outcome is MCPCallOutcome.NOT_SENT
    assert gateway.requests == []
    assert gateway.tokens.issued == []
    assert not registry.is_available(server_name="gmail")
    assert registry.is_available(server_name="slack")

    ready = True
    await registry.call_tool(server_name="gmail", tool_name="send_message", arguments={})
    assert len(gateway.requests) == 1


@pytest.mark.parametrize("approval_id", [None, "appr_1"])
@pytest.mark.parametrize("tool", ["send_message", "a_tool_added_later"])
async def test_a_direct_server_is_not_sent_to(
    monkeypatch: pytest.MonkeyPatch, approval_id: str | None, tool: str
) -> None:
    client = MagicMock()
    monkeypatch.setattr("adapters.clients.mcp.registry.MCPClientImpl", client)
    registry = MCPServerRegistry(servers={"gmail": _direct("gmail")}, direct_sends={"slack"})

    with pytest.raises(MCPToolCallError) as error:
        await registry.call_tool(
            server_name="gmail", tool_name=tool, arguments={}, approval_id=approval_id
        )

    assert error.value.outcome is MCPCallOutcome.NOT_SENT
    assert error.value.reason is NotSentReasonEnum.DIRECT_SEND_REFUSED
    client.assert_not_called()


@pytest.mark.parametrize(
    ("server", "tool", "direct_sends"),
    [
        ("gmail", "send_message", {"gmail"}),
        ("gmail", "search_messages", set()),
        ("slack", "conversations_history", set()),
    ],
)
async def test_a_listed_server_and_a_read_go_directly(
    monkeypatch: pytest.MonkeyPatch, server: str, tool: str, direct_sends: set[str]
) -> None:
    client = MagicMock()
    client.return_value.__aenter__ = AsyncMock(return_value=client)
    client.call_tool = AsyncMock()
    monkeypatch.setattr("adapters.clients.mcp.registry.MCPClientImpl", client)
    registry = MCPServerRegistry(servers={server: _direct(server)}, direct_sends=direct_sends)

    await registry.call_tool(server_name=server, tool_name=tool, arguments={})

    client.call_tool.assert_awaited_once()


def test_a_server_is_never_both_direct_and_routed() -> None:
    with pytest.raises(ValueError, match="gmail"):
        MCPServerRegistry(
            servers={"gmail": _direct("gmail")}, gateway_clients={"gmail": Gateway(_ok).client}
        )


def test_private_sdk_http_helpers_are_not_used() -> None:
    """They follow redirects, which would send the token somewhere else."""

    for module in (gateway_client, mcp_gateway):
        assert "_httpx_utils" not in inspect.getsource(module)
