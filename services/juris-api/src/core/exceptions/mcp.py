"""
MCP client exceptions.
"""

from __future__ import annotations

from core.dto.clients.mcp import MCPCallOutcome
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
    """

    def __init__(self, message: str | None = None, *, outcome: MCPCallOutcome | None = None):
        super().__init__(message)
        self.outcome = outcome


class MCPOutcomeUnknownError(MCPError):
    """
    Raised when a write was sent and no usable answer came back, so the tool
    may have run. Never retry it: the step ends and the user is told
    (TerminationReason.OUTCOME_UNKNOWN).
    """
