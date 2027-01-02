"""
The outcome every failed call carries: ``not_sent``, ``failed`` or
``unknown``. Only ``unknown`` means the tool may have changed something, so
getting it wrong either hides a sent message or blocks a harmless retry.

``lookup`` is registered as a read, ``send`` as a write.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from harness import Gateway, Upstream, running_gateway, serve
from mcp import MCPError
from mcp.types import INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, METHOD_NOT_FOUND
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import Receive, Scope, Send

from mcp_gateway import errors
from mcp_gateway.errors import GatewayError, Outcome
from mcp_gateway.registry.models import ServerEntry, ToolEntry
from mcp_gateway.upstream.client import UpstreamClient

OUTCOME_HEADER = "mcp-gateway-outcome"


class CutOff(Response):
    """Sends half an answer, then breaks the connection."""

    media_type: str

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", self.media_type.encode()),
                    (b"content-length", b"999"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": self.body, "more_body": True})
        # Returning without the rest makes uvicorn drop the connection.


class CutOffJson(CutOff):
    media_type = "application/json"


class CutOffStream(CutOff):
    media_type = "text/event-stream"


def _error_body(code: int, status: int) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": "x"}}, status_code=status
    )


async def _outcome(gateway: Gateway, tool: str) -> tuple[str, str]:
    async with gateway.client() as client:
        with pytest.raises(MCPError) as error:
            await client.call_tool(tool, {"text": "hello"})
    return error.value.data["outcome"], error.value.data["reason"]


def test_what_each_error_says_about_the_call() -> None:
    kinds = {
        kind.reason: kind.outcome
        for kind in vars(errors).values()
        if isinstance(kind, type) and issubclass(kind, GatewayError) and kind is not GatewayError
    }
    assert kinds == {
        "unknown_server": Outcome.NOT_SENT,
        "unknown_tool": Outcome.NOT_SENT,
        "audit_unavailable": Outcome.NOT_SENT,
        "content_too_large": Outcome.NOT_SENT,
        "not_authorized": Outcome.NOT_SENT,
        "policy_version_mismatch": Outcome.NOT_SENT,
        "tool_quarantined": Outcome.NOT_SENT,
        "approval_missing": Outcome.NOT_SENT,
        "approval_mismatch": Outcome.NOT_SENT,
        "approval_unavailable": Outcome.NOT_SENT,
        "sends_blocked": Outcome.NOT_SENT,
        # The request that claimed it may have sent.
        "approval_used": Outcome.UNKNOWN,
        "connection_ended": Outcome.NOT_SENT,
        "connection_changed": Outcome.NOT_SENT,
        "connection_unavailable": Outcome.NOT_SENT,
        "message_invalid": Outcome.NOT_SENT,
        "recipient_not_allowed": Outcome.NOT_SENT,
        "recipient_is_sender": Outcome.NOT_SENT,
        "google_day_limit": Outcome.NOT_SENT,
        "google_count_unavailable": Outcome.NOT_SENT,
        "confirmation_mismatch": Outcome.NOT_SENT,
        "asked_again": Outcome.NOT_SENT,
        "user_declined": Outcome.NOT_SENT,
        "google_admin_blocked": Outcome.NOT_SENT,
        "google_blocked": Outcome.NOT_SENT,
        "needs_confirmation": Outcome.NEEDS_CONFIRMATION,
        "upstream_unavailable": Outcome.NOT_SENT,
        "upstream_rejected": Outcome.FAILED,
        "upstream_timeout": Outcome.FAILED,
        "outcome_unknown": Outcome.UNKNOWN,
    }


# --- not_sent ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_changes", "status"),
    [
        ({"token": None}, 401),
        ({"server": "other"}, 404),
        ({"headers": {"MCP-Protocol-Version": "2025-11-25"}}, 400),
        # Refused by the SDK, whose answer has no outcome of its own.
        ({"headers": {"Mcp-Name": "lookup"}}, 400),
    ],
    ids=["no_token", "unknown_server", "old_protocol", "forged_name"],
)
async def test_refused_before_the_pipeline_is_not_sent(
    gateway: Gateway, request_changes: dict[str, Any], status: int
) -> None:
    response = await gateway.post(**{"token": gateway.signer.token(), **request_changes})

    assert response.status_code == status
    assert response.headers.get_list(OUTCOME_HEADER) == ["not_sent"]
    assert gateway.upstream.calls == []


async def test_keys_unavailable_is_not_sent(gateway: Gateway) -> None:
    gateway.jwks.up = False
    response = await gateway.post(token=gateway.signer.token())
    assert (response.status_code, response.headers[OUTCOME_HEADER]) == (503, "not_sent")


async def test_an_answer_from_the_pipeline_has_no_outcome_header(tmp_path: Path) -> None:
    upstream = Upstream(answer_with=Response(status_code=502))
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        response = await gateway.post(token=gateway.signer.token())
    assert OUTCOME_HEADER not in response.headers
    assert response.json()["error"]["data"]["outcome"] == "unknown"


async def test_unregistered_tool_is_not_sent(gateway: Gateway) -> None:
    assert await _outcome(gateway, "unlisted") == ("not_sent", "unknown_tool")


async def test_not_authorized_is_not_sent(tmp_path: Path) -> None:
    async with running_gateway(tmp_path, sandbox=False) as gateway:
        assert await _outcome(gateway, "send") == ("not_sent", "not_authorized")
        assert gateway.upstream.calls == []


async def test_changed_hash_is_not_sent(tmp_path: Path) -> None:
    upstream = Upstream()
    async with running_gateway(tmp_path, upstream=upstream, TOOL_CACHE_TTL_S=0.001) as gateway:
        upstream.tools["send"] = upstream.tools["send"].model_copy(update={"description": "new"})
        assert await _outcome(gateway, "send") == ("not_sent", "tool_quarantined")
        assert upstream.calls == []


@pytest.mark.parametrize("tool", ["lookup", "send"])
async def test_server_down_is_not_sent(tmp_path: Path, tool: str) -> None:
    async with running_gateway(tmp_path, upstream=Upstream(up=False)) as gateway:
        assert await _outcome(gateway, tool) == ("not_sent", "upstream_unavailable")


# --- failed ------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["lookup", "send"])
async def test_definite_error_is_failed(tmp_path: Path, tool: str) -> None:
    upstream = Upstream(refuse_calls_with=METHOD_NOT_FOUND)
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        assert await _outcome(gateway, tool) == ("failed", "upstream_rejected")


@pytest.mark.parametrize(
    "upstream",
    [
        Upstream(delays=[5, 5, 5]),
        Upstream(answer_with=Response(status_code=502)),
        Upstream(refuse_calls_with=INTERNAL_ERROR),
    ],
    ids=["timeout", "lost_answer", "server_error"],
)
async def test_read_out_of_retries_is_failed(tmp_path: Path, upstream: Upstream) -> None:
    async with running_gateway(
        tmp_path, upstream=upstream, UPSTREAM_CALL_TIMEOUT_S=0.2, UPSTREAM_READ_RETRIES=1
    ) as gateway:
        assert await _outcome(gateway, "lookup") == ("failed", "upstream_timeout")
        calls = [body for body in upstream.bodies if b'"tools/call"' in body]
        assert len(calls) == 2


# --- unknown -----------------------------------------------------------------


# What a server can answer once it has the call. None of it proves that the
# write did not happen.
UNCLEAR = {
    "timeout": Upstream(delays=[5]),
    "http_500": Upstream(answer_with=Response(status_code=500)),
    "http_502": Upstream(answer_with=Response(status_code=502)),
    "http_503": Upstream(answer_with=Response(status_code=503)),
    "http_504": Upstream(answer_with=Response(status_code=504)),
    "http_429": Upstream(answer_with=Response(status_code=429, headers={"Retry-After": "1"})),
    "http_404": Upstream(answer_with=Response(status_code=404)),
    "http_404_json": Upstream(answer_with=JSONResponse({"detail": "gone"}, status_code=404)),
    "http_400": Upstream(answer_with=Response(status_code=400)),
    "http_202": Upstream(answer_with=Response(status_code=202)),
    "http_204": Upstream(answer_with=Response(status_code=204)),
    "redirect_same_origin": Upstream(answer_with=RedirectResponse("/elsewhere", status_code=307)),
    "redirect_other_origin": Upstream(
        answer_with=RedirectResponse("http://other.example/mcp", status_code=302)
    ),
    "empty_body": Upstream(answer_with=Response(status_code=200)),
    "empty_json_body": Upstream(answer_with=Response(media_type="application/json")),
    "empty_stream": Upstream(answer_with=Response(media_type="text/event-stream")),
    "json_cut_off": Upstream(answer_with=CutOffJson('{"jsonrpc": "2.0", "id"')),
    "stream_cut_off": Upstream(answer_with=CutOffStream('event: message\ndata: {"jsonrpc"')),
    "malformed_json": Upstream(answer_with=Response("{not json", media_type="application/json")),
    "malformed_event": Upstream(
        answer_with=Response("event: message\ndata: {not json\n\n", media_type="text/event-stream")
    ),
    "not_json_rpc": Upstream(answer_with=JSONResponse({"not": "json-rpc"})),
    "html": Upstream(answer_with=Response("<html>", media_type="text/html")),
    "internal_error": Upstream(refuse_calls_with=INTERNAL_ERROR),
    "invalid_params": Upstream(refuse_calls_with=INVALID_PARAMS),
    "invalid_request": Upstream(refuse_calls_with=INVALID_REQUEST),
    "internal_error_http_500": Upstream(answer_with=_error_body(INTERNAL_ERROR, 500)),
    "method_not_found_http_500": Upstream(answer_with=_error_body(METHOD_NOT_FOUND, 500)),
    "tool_error_result": Upstream(tool_error=True),
}


@pytest.mark.parametrize("upstream", UNCLEAR.values(), ids=UNCLEAR)
async def test_unconfirmed_write_is_unknown_and_sent_once(
    tmp_path: Path, upstream: Upstream
) -> None:
    async with running_gateway(
        tmp_path, upstream=upstream, UPSTREAM_CALL_TIMEOUT_S=0.3, UPSTREAM_READ_RETRIES=3
    ) as gateway:
        assert await _outcome(gateway, "send") == ("unknown", "outcome_unknown")
        calls = [body for body in upstream.bodies if b'"tools/call"' in body]
        assert len(calls) == 1


async def test_no_such_method_is_the_one_answer_that_proves_it_did_not_run(
    tmp_path: Path,
) -> None:
    upstream = Upstream(answer_with=_error_body(METHOD_NOT_FOUND, 404))
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        assert await _outcome(gateway, "send") == ("failed", "upstream_rejected")


async def test_an_error_result_of_a_read_is_an_ordinary_result(tmp_path: Path) -> None:
    async with running_gateway(tmp_path, upstream=Upstream(tool_error=True)) as gateway:
        async with gateway.client() as client:
            result = await client.call_tool("lookup", {"text": "hello"})
    assert result.is_error


# --- On the wire: refused connection or lost answer ----------------------------


class _FailsOnCall(httpx2.AsyncBaseTransport):
    """Reaches the real server, except for each tools/call."""

    def __init__(self, error: Exception) -> None:
        self._inner = httpx2.AsyncHTTPTransport()
        self._error = error

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.headers.get("mcp-method") == "tools/call":
            raise self._error
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


@pytest.fixture
async def upstream_url() -> AsyncIterator[str]:
    async with serve(Upstream().app()) as origin:
        yield origin


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (httpx2.ConnectError("refused"), Outcome.NOT_SENT),
        (httpx2.ConnectTimeout("slow"), Outcome.NOT_SENT),
        (httpx2.ReadError("reset"), Outcome.UNKNOWN),
        (httpx2.WriteError("reset"), Outcome.UNKNOWN),
        (httpx2.RemoteProtocolError("closed"), Outcome.UNKNOWN),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else str(value),
)
async def test_connection_refused_at_the_call_itself(
    upstream_url: str, error: Exception, outcome: Outcome
) -> None:
    client = UpstreamClient(
        allowed_origins=frozenset({upstream_url}),
        connect_timeout_s=2,
        transport_factory=lambda: _FailsOnCall(error),
    )
    server = ServerEntry(
        name="s",
        url=f"{upstream_url}/mcp",
        sandbox=True,
        internal=True,
        tools=(ToolEntry(name="send", sha256="0" * 64),),
    )
    with pytest.raises(GatewayError) as raised:
        await client.call_tool(server, "send", {"text": "hello"}, timeout_s=2)
    assert raised.value.outcome is outcome


# --- What a caller needs when it loses its connection to us --------------------


async def test_listed_tools_say_read_or_write(gateway: Gateway) -> None:
    async with gateway.client() as client:
        tools = (await client.list_tools()).tools
    assert {tool.name: (tool.meta or {})["juris-ai/access"] for tool in tools} == {
        "lookup": "read",
        "send": "write",
    }
