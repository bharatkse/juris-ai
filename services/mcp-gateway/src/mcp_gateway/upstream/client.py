"""
Calls to registered MCP servers, and the short-lived view of their tools.

``mode="auto"``: servers on 2026-07-28 are used statelessly, older ones
through their handshake. Nothing from the caller's request (headers, token,
``_meta``) is passed on; only the tool name and arguments are.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import (
    METHOD_NOT_FOUND,
    CallToolRequest,
    CallToolRequestParams,
    CallToolResult,
    Tool,
)

from mcp_gateway.errors import OutcomeUnknownError, UpstreamRejectedError, UpstreamUnavailableError
from mcp_gateway.registry.models import ServerEntry
from mcp_gateway.registry.schema_hash import pinned_definition, tool_schema_hash
from mcp_gateway.upstream.egress import EgressDeniedError, EgressGuardTransport

logger = logging.getLogger(__name__)

# Pages of tools/list to follow before giving up on a server.
_MAX_TOOL_PAGES = 20


class _CallWatch(httpx2.AsyncBaseTransport):
    """
    What became of the tools/call request on the wire: the first POST after
    ``watch()``. The SDK's errors don't tell a refused connection from a lost
    answer, or a server's error from one it made up for an odd response.
    """

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner
        self._watching = False
        self.sent = False
        # An error in the answer is the server's own. For a 404 without one
        # the SDK makes up METHOD_NOT_FOUND, which proves nothing.
        self.server_answered = False

    def watch(self) -> None:
        self._watching = True

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not self._watching or request.method != "POST":
            return await self._inner.handle_async_request(request)

        # Later POSTs (a cancellation, say) change nothing.
        self._watching = False
        self.sent = True
        try:
            response = await self._inner.handle_async_request(request)
        except (
            EgressDeniedError,
            httpx2.ConnectError,
            httpx2.ConnectTimeout,
            httpx2.PoolTimeout,
        ):
            self.sent = False
            raise
        self.server_answered = response.status_code == 200 or (
            400 <= response.status_code < 500 and await _has_json_rpc_error(response)
        )
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _has_json_rpc_error(response: httpx2.Response) -> bool:
    try:
        body = json.loads(await response.aread())
    except ValueError:
        return False
    return isinstance(body, dict) and isinstance(body.get("error"), dict)


class UpstreamClient:
    """One connection per operation; holds no state between calls."""

    def __init__(
        self,
        *,
        allowed_origins: frozenset[str],
        connect_timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport] = httpx2.AsyncHTTPTransport,
    ) -> None:
        self._allowed_origins = allowed_origins
        self._connect_timeout_s = connect_timeout_s
        self._transport_factory = transport_factory

    @asynccontextmanager
    async def _connect(
        self, server: ServerEntry, *, timeout_s: float
    ) -> AsyncIterator[tuple[Client, _CallWatch]]:
        watch = _CallWatch(
            EgressGuardTransport(self._transport_factory(), allowed=self._allowed_origins)
        )
        http_client = httpx2.AsyncClient(
            transport=watch,
            timeout=httpx2.Timeout(timeout_s, connect=self._connect_timeout_s),
            # The SDK follows same-origin redirects itself, whatever
            # follow_redirects says; only max_redirects=0 stops it.
            follow_redirects=False,
            max_redirects=0,
            # No proxy or .netrc credentials from the environment.
            trust_env=False,
        )
        async with (
            http_client,
            Client(
                streamable_http_client(server.url, http_client=http_client),
                mode="auto",
                read_timeout_seconds=timeout_s,
                cache=None,
            ) as client,
        ):
            yield client, watch

    async def list_tools(self, server: ServerEntry) -> list[Tool]:
        try:
            async with asyncio.timeout(self._connect_timeout_s):
                async with self._connect(server, timeout_s=self._connect_timeout_s) as (client, _):
                    tools: list[Tool] = []
                    cursor: str | None = None
                    for _ in range(_MAX_TOOL_PAGES):
                        page = await client.list_tools(cursor=cursor)
                        tools.extend(page.tools)
                        cursor = page.next_cursor
                        if cursor is None:
                            return tools
                    raise UpstreamUnavailableError
        except Exception as exc:
            _log_failure("list_tools", server, exc)
            raise UpstreamUnavailableError from None

    async def call_tool(
        self,
        server: ServerEntry,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout_s: float,
    ) -> CallToolResult:
        """
        Call once. Raises UpstreamUnavailableError when the call was never
        sent, UpstreamRejectedError when the server says it has no such
        method, and OutcomeUnknownError for anything else that went wrong
        after sending: a tool that broke half way can answer with any other
        error, INVALID_REQUEST and INVALID_PARAMS included.
        """

        watch: _CallWatch | None = None
        result: CallToolResult | None = None
        # Kept here because the client's task groups wrap whatever leaves the
        # block in an ExceptionGroup, which would hide the server's answer.
        answer: MCPError | None = None

        try:
            async with asyncio.timeout(self._connect_timeout_s + timeout_s) as deadline:
                async with self._connect(server, timeout_s=timeout_s) as (client, watch):
                    deadline.reschedule(asyncio.get_running_loop().time() + timeout_s)
                    watch.watch()
                    # Not client.call_tool(): after a successful call that
                    # lists the tools again to validate the output, and a
                    # failure there would hide a call that did run.
                    try:
                        result = await client.session.send_request(
                            CallToolRequest(
                                params=CallToolRequestParams(name=name, arguments=arguments)
                            ),
                            CallToolResult,
                            request_read_timeout_seconds=timeout_s,
                        )
                    except MCPError as exc:
                        answer = exc
        except Exception as exc:
            # With a result, only closing the connection failed.
            if result is None:
                _log_failure("call_tool", server, answer or exc)
                raise _call_error(answer or exc, watch) from None

        if result is None:
            assert answer is not None  # neither a result nor an exception
            _log_failure("call_tool", server, answer)
            raise _call_error(answer, watch)
        return result


def _call_error(
    exc: Exception, watch: _CallWatch | None
) -> UpstreamUnavailableError | UpstreamRejectedError | OutcomeUnknownError:
    if watch is None or not watch.sent:
        return UpstreamUnavailableError()
    if watch.server_answered and isinstance(exc, MCPError) and exc.code == METHOD_NOT_FOUND:
        return UpstreamRejectedError()
    return OutcomeUnknownError()


def _log_failure(operation: str, server: ServerEntry, exc: Exception) -> None:
    # The type only: the text can quote arguments or upstream content.
    code = exc.code if isinstance(exc, MCPError) else None
    logger.warning(
        "Upstream call failed.",
        extra={
            "fields": {
                "operation": operation,
                "server": server.name,
                "error_type": type(exc).__name__,
                "error_code": code,
            }
        },
    )


@dataclass(frozen=True, slots=True)
class _Snapshot:
    # None: the last attempt failed.
    tools: dict[str, Tool] | None
    expires_at: float


class LiveToolCatalog:
    """
    What each server offers right now, checked against the pinned hashes.

    Cached for a short time, failures for a shorter one, so a changed tool is
    noticed within the TTL and a server that is down is asked once per
    failure TTL and picked up again without a restart.
    """

    def __init__(
        self,
        *,
        client: UpstreamClient,
        ttl_s: float,
        failure_ttl_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._ttl_s = ttl_s
        self._failure_ttl_s = failure_ttl_s
        self._clock = clock
        self._snapshots: dict[str, _Snapshot] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def verified_tools(self, server: ServerEntry) -> dict[str, Tool]:
        """
        Registered tools whose live definition matches its pinned hash.
        Raises UpstreamUnavailableError when the server can't be asked.
        """

        live = await self._live_tools(server)
        return {
            entry.name: pinned_definition(tool)
            for entry in server.tools
            if (tool := live.get(entry.name)) is not None and tool_schema_hash(tool) == entry.sha256
        }

    def is_available(self, server: ServerEntry) -> bool | None:
        """How the last check went; None before the first."""

        snapshot = self._snapshots.get(server.name)
        return None if snapshot is None else snapshot.tools is not None

    async def _live_tools(self, server: ServerEntry) -> dict[str, Tool]:
        async with self._locks.setdefault(server.name, asyncio.Lock()):
            snapshot = self._snapshots.get(server.name)
            if snapshot is None or snapshot.expires_at <= self._clock():
                snapshot = await self._refresh(server)

        if snapshot.tools is None:
            raise UpstreamUnavailableError
        return snapshot.tools

    async def _refresh(self, server: ServerEntry) -> _Snapshot:
        try:
            listed = await self._client.list_tools(server)
        except UpstreamUnavailableError:
            snapshot = _Snapshot(tools=None, expires_at=self._clock() + self._failure_ttl_s)
        else:
            # Two definitions of one name: whichever we checked, the server
            # might run the other, so neither is trusted.
            counts = Counter(tool.name for tool in listed)
            tools = {tool.name: tool for tool in listed if counts[tool.name] == 1}
            snapshot = _Snapshot(tools=tools, expires_at=self._clock() + self._ttl_s)
            self._log_quarantined(server, tools)

        self._snapshots[server.name] = snapshot
        return snapshot

    @staticmethod
    def _log_quarantined(server: ServerEntry, tools: dict[str, Tool]) -> None:
        for entry in server.tools:
            tool = tools.get(entry.name)
            if tool is None or tool_schema_hash(tool) != entry.sha256:
                logger.error(
                    "Tool quarantined: its live definition does not match the registry.",
                    extra={
                        "fields": {
                            "server": server.name,
                            "tool": entry.name,
                            "live_sha256": tool_schema_hash(tool) if tool else None,
                        }
                    },
                )
