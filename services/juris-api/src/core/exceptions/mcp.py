"""
MCP client exceptions.
"""

from __future__ import annotations

from datetime import datetime

from core.constants import (
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_503_SERVICE_UNAVAILABLE,
)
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
    it simply could not be sent. retry_at: when a limit has room again.

    NEEDS_CONFIRMATION is not a failure: nothing was sent, and the user is asked
    (application/services/send_confirmation.py).
    """

    def __init__(
        self,
        message: str | None = None,
        *,
        outcome: MCPCallOutcome | None = None,
        reason: NotSentReasonEnum | None = None,
        retry_at: datetime | None = None,
    ):
        super().__init__(message)
        self.outcome = outcome
        self.reason = reason
        self.retry_at = retry_at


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


class ConnectionsUnavailableError(MCPError):
    """
    The gateway can't be asked about the user's Gmail connection, or about
    Google's question. ``reached`` False: it can't have seen the request.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = "CONNECTIONS_UNAVAILABLE"
    default_message = "Your Gmail connection can't be checked right now. Try again later."
    expose_message = True

    def __init__(self, message: str | None = None, *, reached: bool = True) -> None:
        super().__init__(message)
        self.reached = reached


class GmailNotAvailableError(MCPError):
    """Sending from Gmail isn't set up here."""

    status_code = HTTP_404_NOT_FOUND
    error_code = "GMAIL_NOT_AVAILABLE"
    default_message = "Sending from Gmail isn't set up."
    expose_message = True


class AlreadyConnectedError(MCPError):
    status_code = HTTP_409_CONFLICT
    error_code = "ALREADY_CONNECTED"
    default_message = "Gmail is already connected. Disconnect it first."
    expose_message = True


class MCPCallNotFoundError(MCPError):
    status_code = HTTP_404_NOT_FOUND
    error_code = "MCP_CALL_NOT_FOUND"
    default_message = "There is no such tool call in the audit."
