"""
MCP client exceptions.
"""

from __future__ import annotations

from core.constants import HTTP_404_NOT_FOUND, HTTP_503_SERVICE_UNAVAILABLE
from core.dto.clients.mcp import MCPCallOutcome
from core.enums import NotSentReasonEnum
from core.exceptions.base import AppError


class MCPError(AppError):
    """
    Base exception for all MCP-related failures.
    """


class MCPServerNotConfiguredError(MCPError):
    """
    Raised when resolving an MCP server name that has no registered
    configuration.
    """


class MCPConnectionError(MCPError):
    """
    Raised when a transport-level connection to an MCP server fails.
    """


class MCPToolCallError(MCPError):
    """
    Raised when a tool invocation fails or the server returns an
    error result.

    outcome is set when the server is behind the MCP gateway: NOT_SENT or
    FAILED. UNKNOWN is a class of its own, MCPOutcomeUnknownError, so
    nothing can handle it as an ordinary failure by mistake.

    reason is what the user is told about a send that was held back; None when
    it simply could not be sent.
    """

    def __init__(
        self,
        message: str | None = None,
        *,
        outcome: MCPCallOutcome | None = None,
        reason: NotSentReasonEnum | None = None,
    ):
        super().__init__(message)
        self.outcome = outcome
        self.reason = reason


class MCPOutcomeUnknownError(MCPError):
    """
    Raised when a write was sent and no usable answer came back, so the tool
    may have run. Never retry it: the step ends and the user is told
    (TerminationReason.OUTCOME_UNKNOWN).
    """


class MCPAuditUnavailableError(MCPError):
    """The audit of MCP calls can't be read, or the reading not be recorded."""

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = "MCP_AUDIT_UNAVAILABLE"
    default_message = "The audit of tool calls is unavailable right now."
    expose_message = True


class SendSwitchesUnavailableError(MCPError):
    """The gateway's send switches can't be read, or a change not be confirmed."""

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = "SEND_SWITCHES_UNAVAILABLE"
    default_message = (
        "The send switches are unavailable right now. If you changed one, look again: "
        "the change may have been made."
    )
    expose_message = True


class SendSwitchNotFoundError(MCPError):
    status_code = HTTP_404_NOT_FOUND
    error_code = "SEND_SWITCH_NOT_FOUND"
    default_message = "There is no such server, or it has no such tool that sends."
    expose_message = True


class MCPCallNotFoundError(MCPError):
    status_code = HTTP_404_NOT_FOUND
    error_code = "MCP_CALL_NOT_FOUND"
    default_message = "There is no such tool call in the audit."
