"""
MCP client for servers reached through the MCP gateway (services/mcp-gateway).

Every call is one stateless 2026-07-28 request with its own token, for the
user in the current RequestContext and the agent whose tool call is running
(core.request_context.acting_agent). There is no fallback to an older protocol
version, and no retry.

The token of a call that sends something also names the user's approval and
what it covers, so the gateway sends exactly that, and once.

A call without a result has an outcome (MCPCallOutcome). The gateway knows
which tools only read, so it says which one; if the connection to it is lost
instead, a write may have run and is MCPOutcomeUnknownError, while a read has
simply failed. Which is which comes from the gateway's tool list, and a tool
without a known class counts as a write.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Protocol

import httpx2
from juris_crypto import arguments_hash
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolRequest, CallToolRequestParams, CallToolResult

from adapters.clients.mcp.base import MCPClient
from adapters.observability.logger import get_logger
from adapters.security.gateway_token import ApprovalClaim
from config.mcp_gateway import TOOL_LIST_TIMEOUT_S
from core.dto.clients.mcp import (
    ApprovedSender,
    MCPCallOutcome,
    MCPToolCallResult,
    MCPToolDescriptor,
)
from core.enums import NotSentReasonEnum
from core.exceptions.mcp import MCPConnectionError, MCPOutcomeUnknownError, MCPToolCallError
from core.request_context import current_acting_agent, current_request_context

log = get_logger(__name__)

PROTOCOL_VERSION = "2026-07-28"

# "not_sent" on every error the gateway answers before a call reaches its
# pipeline (mcp_gateway/api/app.py), with its reason next to it.
_OUTCOME_HEADER = "mcp-gateway-outcome"
_REASON_HEADER = "mcp-gateway-refused"

# In _meta of each listed tool: "read" or "write" (mcp_gateway/pipeline/runner.py).
_ACCESS_META_KEY = "juris-ai/access"

# How long a listed read/write class is used. The wait for the list is short
# (TOOL_LIST_TIMEOUT_S): it only matters if the call after it loses its
# connection.
_CLASSES_TTL_S = 300.0


# The gateway's reasons that the user is told, as ours.
REASONS = {
    "approval_missing": NotSentReasonEnum.APPROVAL_MISSING,
    "approval_mismatch": NotSentReasonEnum.APPROVAL_MISMATCH,
    "approval_unavailable": NotSentReasonEnum.APPROVAL_UNAVAILABLE,
    # The same database, noticed one step earlier.
    "audit_unavailable": NotSentReasonEnum.APPROVAL_UNAVAILABLE,
    "sends_blocked": NotSentReasonEnum.SENDS_BLOCKED,
    "unauthenticated": NotSentReasonEnum.APPROVAL_TOKEN_REFUSED,
    "connection_ended": NotSentReasonEnum.CONNECTION_ENDED,
    "connection_changed": NotSentReasonEnum.CONNECTION_CHANGED,
    "connection_unavailable": NotSentReasonEnum.CONNECTION_UNAVAILABLE,
    "recipient_not_allowed": NotSentReasonEnum.RECIPIENT_NOT_ALLOWED,
    "recipient_is_sender": NotSentReasonEnum.RECIPIENT_IS_SENDER,
    "message_invalid": NotSentReasonEnum.MESSAGE_INVALID,
    "google_day_limit": NotSentReasonEnum.PROVIDER_DAY_LIMIT,
    "google_count_unavailable": NotSentReasonEnum.SEND_COUNT_UNAVAILABLE,
    "confirmation_mismatch": NotSentReasonEnum.CONFIRMATION_MISMATCH,
    "asked_again": NotSentReasonEnum.CONFIRMATION_REPEATED,
    "google_blocked": NotSentReasonEnum.PROVIDER_BLOCKED,
    "google_admin_blocked": NotSentReasonEnum.ADMIN_BLOCKED,
}


def _time(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


class GatewayTokens(Protocol):
    async def issue(
        self, *, user_id: str, agent: str, approval: ApprovalClaim | None = None
    ) -> str:
        """A token for one call. Raises if the user has no role."""
        ...


class ReadToolNames:
    """
    The tools of one gateway server that only read, from its latest tool
    list. Shared by that server's clients, which each last one call.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._names: frozenset[str] = frozenset()
        self._expires_at: float | None = None

    @property
    def stale(self) -> bool:
        return self._expires_at is None or self._expires_at <= self._clock()

    def replace(self, names: frozenset[str]) -> None:
        self._names = names
        self._expires_at = self._clock() + _CLASSES_TTL_S

    def __contains__(self, name: str) -> bool:
        return not self.stale and name in self._names


class _Exchange(httpx2.AsyncBaseTransport):
    """
    The HTTP transport of one operation. ``refused`` is why its request (the
    first; a cancellation may follow it) can't have reached a tool: it was
    never sent, or the gateway says so. None: it may have.
    """

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner
        self._requested = False
        self.refused: str | None = "nothing_sent"

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self._requested:
            return await self._inner.handle_async_request(request)

        self._requested = True
        self.refused = None
        try:
            response = await self._inner.handle_async_request(request)
        except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout):
            self.refused = "gateway_unreachable"
            raise
        if response.headers.get(_OUTCOME_HEADER) == MCPCallOutcome.NOT_SENT.value:
            self.refused = response.headers.get(_REASON_HEADER, "refused")
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


class GatewayMCPClient(MCPClient):
    """
    One gateway server, under the name the tools use for it.

    Holds no connection, token or user, so connect() and close() do nothing.
    """

    def __init__(
        self,
        *,
        server_name: str,
        gateway_server: str,
        url: str,
        tokens: GatewayTokens,
        timeout_s: float,
        read_tools: ReadToolNames,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport] = httpx2.AsyncHTTPTransport,
    ) -> None:
        self._server_name = server_name
        # The gateway's own name for it, which an approval is for.
        self._gateway_server = gateway_server
        self._url = url
        self._tokens = tokens
        self._timeout_s = timeout_s
        self._read_tools = read_tools
        self._transport_factory = transport_factory

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def __aenter__(self) -> GatewayMCPClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def list_tools(self) -> list[MCPToolDescriptor]:
        exchange = _Exchange(self._transport_factory())
        try:
            async with asyncio.timeout(self._timeout_s):
                async with self._session(exchange) as client:
                    tools = (await client.list_tools()).tools
        except MCPToolCallError:
            raise
        except Exception as exc:
            self._log_failure("list_tools", None, exc, MCPCallOutcome.FAILED, exchange.refused)
            raise MCPConnectionError(
                message=f"Could not list the tools of MCP server '{self._server_name}'."
            ) from None

        self._read_tools.replace(
            frozenset(
                tool.name for tool in tools if (tool.meta or {}).get(_ACCESS_META_KEY) == "read"
            )
        )
        return [
            MCPToolDescriptor(
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
            )
            for tool in tools
        ]

    async def call_tool(
        self,
        *,
        name: str,
        arguments: dict[str, Any],
        approval_id: str | None = None,
        sender: ApprovedSender | None = None,
    ) -> MCPToolCallResult:
        approval = (
            ApprovalClaim(
                id=approval_id,
                server=self._gateway_server,
                tool=name,
                arguments_hash=arguments_hash(arguments),
                connection=sender.connection if sender is not None else None,
                account=sender.account if sender is not None else None,
            )
            if approval_id is not None
            else None
        )
        await self._learn_read_tools()

        exchange = _Exchange(self._transport_factory())
        result: CallToolResult | None = None
        # Kept here because the client's task groups wrap whatever leaves the
        # block in an ExceptionGroup, which would hide the gateway's reason.
        answer: MCPError | None = None
        try:
            async with asyncio.timeout(self._timeout_s):
                async with self._session(exchange, approval) as client:
                    # Not client.call_tool(): that lists the tools again
                    # after a successful call, and a failure there would
                    # look like a failed call.
                    try:
                        result = await client.session.send_request(
                            CallToolRequest(
                                params=CallToolRequestParams(name=name, arguments=arguments)
                            ),
                            CallToolResult,
                        )
                    except MCPError as exc:
                        answer = exc
        except MCPToolCallError:
            raise
        except Exception as exc:
            # With a result, only closing the connection failed.
            if result is None:
                raise self._call_error(name, answer or exc, exchange.refused) from None

        if result is None:
            assert answer is not None  # neither a result nor an exception
            raise self._call_error(name, answer, exchange.refused)

        return MCPToolCallResult(
            tool_name=name,
            server_name=self._server_name,
            is_error=bool(result.is_error),
            content=[block.model_dump() for block in result.content],
        )

    async def _learn_read_tools(self) -> None:
        """Before the call: once its connection is lost, it is too late to ask."""

        if not self._read_tools.stale:
            return
        try:
            async with asyncio.timeout(TOOL_LIST_TIMEOUT_S):
                await self.list_tools()
        except (MCPConnectionError, TimeoutError):
            # Then every tool counts as a write. The call itself still runs.
            pass

    @asynccontextmanager
    async def _session(
        self, exchange: _Exchange, approval: ApprovalClaim | None = None
    ) -> AsyncIterator[Client]:
        token = await self._token(approval)

        async with (
            httpx2.AsyncClient(
                transport=exchange,
                headers={"Authorization": f"Bearer {token}"},
                timeout=self._timeout_s,
                # The SDK follows same-origin redirects itself unless
                # max_redirects is 0, whatever follow_redirects says.
                follow_redirects=False,
                max_redirects=0,
                trust_env=False,
            ) as http_client,
            Client(
                streamable_http_client(self._url, http_client=http_client),
                mode=PROTOCOL_VERSION,
                read_timeout_seconds=self._timeout_s,
                cache=None,
            ) as client,
        ):
            yield client

    async def _token(self, approval: ApprovalClaim | None) -> str:
        context = current_request_context()
        agent = current_acting_agent()
        if context is None or not context.user_id or not agent:
            log.error(
                "Refused an MCP gateway call without a signed-in user and an agent.",
                extra={"operation": "mcp_gateway_call", "mcp_server": self._server_name},
            )
            raise MCPToolCallError(
                "This MCP call has no signed-in user or no agent.",
                outcome=MCPCallOutcome.NOT_SENT,
            )
        try:
            return await self._tokens.issue(user_id=context.user_id, agent=agent, approval=approval)
        except Exception as exc:
            log.warning(
                "No token for an MCP gateway call.",
                extra={
                    "operation": "mcp_gateway_call",
                    "mcp_server": self._server_name,
                    "error_type": type(exc).__name__,
                },
            )
            raise MCPToolCallError(
                "This MCP call could not be authorized.", outcome=MCPCallOutcome.NOT_SENT
            ) from None

    def _call_error(
        self, tool: str, exc: Exception, refused: str | None
    ) -> MCPToolCallError | MCPOutcomeUnknownError:
        reason: str | None
        data: dict[str, Any] = {}
        if refused is not None:
            outcome, reason = MCPCallOutcome.NOT_SENT, refused
        else:
            data = exc.data if isinstance(exc, MCPError) and isinstance(exc.data, dict) else {}
            reason = str(data["reason"]) if "reason" in data else "connection_lost"
            try:
                outcome = MCPCallOutcome(data.get("outcome"))
            except ValueError:
                # Nothing from the gateway: only a read is sure to be harmless.
                outcome = (
                    MCPCallOutcome.FAILED if tool in self._read_tools else MCPCallOutcome.UNKNOWN
                )

        self._log_failure("call_tool", tool, exc, outcome, reason)

        if outcome is MCPCallOutcome.UNKNOWN:
            return MCPOutcomeUnknownError(
                message=f"Tool call '{tool}' on server '{self._server_name}' was sent, "
                "but its outcome is unknown."
            )
        return MCPToolCallError(
            f"Tool call '{tool}' on server '{self._server_name}' failed.",
            outcome=outcome,
            reason=REASONS.get(reason or "") if outcome is MCPCallOutcome.NOT_SENT else None,
            retry_at=_time(data.get("retry_at")),
        )

    def _log_failure(
        self,
        operation: str,
        tool: str | None,
        exc: Exception,
        outcome: MCPCallOutcome,
        reason: str | None,
    ) -> None:
        # The type only, and never a traceback: the text can quote arguments.
        log.warning(
            "MCP gateway call failed.",
            extra={
                "operation": f"mcp_gateway_{operation}",
                "mcp_server": self._server_name,
                "tool_name": tool,
                "outcome": outcome.value,
                "reason": reason,
                "error_type": type(exc).__name__,
            },
        )
