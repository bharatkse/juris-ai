"""
Shared base for gated messaging tools.

Reading and sending are separate tools: ``email``/``slack`` only read
(ungated, MCPMessagingTool), ``email_send``/``slack_post`` only send
(GatedMCPTool, listed in GATED_TOOLS). A send tool runs only with an
approval token that an ApprovalTokenVerifier accepts for that exact
payload, so reaching its execute() through an ordinary tool call can
never send anything.
"""

from __future__ import annotations

from typing import Protocol

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.observability.logger import get_logger
from core.dto.clients.mcp import ApprovedSender, MCPCallOutcome
from core.exceptions.mcp import (
    MCPConnectionError,
    MCPError,
    MCPOutcomeUnknownError,
    MCPServerNotConfiguredError,
    MCPToolCallError,
)

log = get_logger(__name__)


class ApprovalTokenVerifier(Protocol):
    """
    What a gated tool needs from the approval system: whether an
    approval token covers this exact action + payload.
    """

    async def is_approved(
        self,
        *,
        token: str,
        action: str,
        payload: dict[str, object],
    ) -> bool: ...

    async def sender_of(self, *, token: str) -> ApprovedSender | None:
        """The user's own account the approval is for, if any."""
        ...


class DenyAllApprovalVerifier:
    """
    Fail-closed ApprovalTokenVerifier: every gated action is denied.

    For tests and for wiring without a database. The application uses
    ApprovalRecordVerifier (application/authorization/approval_lifecycle/
    verifier.py), which checks the token against the Approval row.
    """

    async def is_approved(
        self,
        *,
        token: str,
        action: str,
        payload: dict[str, object],
    ) -> bool:
        return False

    async def sender_of(self, *, token: str) -> ApprovedSender | None:
        return None


class MCPMessagingTool:
    """
    Mixin for tools backed by a messaging MCP server (Gmail, Slack).

    Not itself a Tool subclass -- mix in alongside Tool:

        class EmailTool(Tool, MCPMessagingTool):
            ...
    """

    def __init__(
        self,
        *,
        mcp_registry: MCPServerRegistry,
    ) -> None:
        self._mcp_registry = mcp_registry

    async def _call_mcp(
        self,
        *,
        server_name: str,
        tool_name: str,
        arguments: dict[str, object],
        failure_message: str,
    ) -> str:
        """Call a reading MCP tool with consistent logging and error handling."""

        try:
            result = await self._mcp_registry.call_tool(
                server_name=server_name,
                tool_name=tool_name,
                arguments=arguments,
            )

        except MCPError:
            log.exception("MCP call failed: server=%s tool=%s.", server_name, tool_name)
            raise

        if result.is_error:
            log.warning(
                "MCP call returned an error result: server=%s tool=%s.",
                server_name,
                tool_name,
            )
            return failure_message

        return result.as_text()


class GatedMCPTool(MCPMessagingTool):
    """
    Mixin for a side-effecting messaging tool: it runs only once
    _ensure_approved() accepts its approval token for the exact payload
    it is about to send. List the tool's name in GATED_TOOLS so an agent's
    call to it pauses for human approval instead of executing.
    """

    def __init__(
        self,
        *,
        mcp_registry: MCPServerRegistry,
        approval_service: ApprovalTokenVerifier,
    ) -> None:
        super().__init__(mcp_registry=mcp_registry)
        self._approval_service = approval_service

    async def _ensure_approved(
        self,
        *,
        approval_token: str,
        action: str,
        payload: dict[str, object],
    ) -> None:
        """
        Raises PermissionError if the token does not cover this exact
        action + payload. This is the gate — callers must not reach
        the MCP send/post call unless this passes.
        """

        approved = await self._approval_service.is_approved(
            token=approval_token,
            action=action,
            payload=payload,
        )

        if not approved:
            log.warning(
                "Approval denied or missing for action=%s payload_keys=%s.",
                action,
                list(payload.keys()),
            )
            raise PermissionError(f"'{action}' is not approved for this payload.")

    async def _send(
        self,
        *,
        server_name: str,
        tool_name: str,
        arguments: dict[str, object],
        approval_id: str,
    ) -> str:
        """
        Make the approved call, once. A failure is an MCPToolCallError with
        its outcome when it proves the message was not sent; anything else is
        MCPOutcomeUnknownError, so it is never sent again. The MCP gateway
        says which. A server called directly doesn't, so there only a failure
        to connect counts as proof.
        """

        sender = await self._approval_service.sender_of(token=approval_id)
        try:
            result = await self._mcp_registry.call_tool(
                server_name=server_name,
                tool_name=tool_name,
                arguments=arguments,
                approval_id=approval_id,
                sender=sender,
            )

        except MCPOutcomeUnknownError:
            raise

        except (MCPConnectionError, MCPServerNotConfiguredError) as exc:
            log.warning("Not sent: MCP server '%s' could not be reached.", server_name)
            raise MCPToolCallError(
                f"MCP server '{server_name}' could not be reached.",
                outcome=MCPCallOutcome.NOT_SENT,
            ) from exc

        except Exception as exc:
            if isinstance(exc, MCPToolCallError) and exc.outcome is not None:
                raise
            log.warning(
                "A send failed without a confirmed result: server=%s tool=%s error=%s.",
                server_name,
                tool_name,
                type(exc).__name__,
            )
            raise MCPOutcomeUnknownError(
                message=f"'{tool_name}' was sent, but its outcome is unknown."
            ) from exc

        if result.is_error:
            log.warning(
                "A send answered with an error result: server=%s tool=%s.", server_name, tool_name
            )
            raise MCPOutcomeUnknownError(
                message=f"'{tool_name}' was sent and answered with an error."
            )

        return result.as_text()
