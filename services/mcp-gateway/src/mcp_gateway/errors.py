"""
Why the gateway refused or failed a call.

Every error carries an ``outcome``, which says whether the tool may have run,
and a ``reason``, which says why. Both go to the caller in ``error.data`` and
to the log. A client acts on the outcome alone; the reason is for people.
Messages hold no arguments, tokens or upstream text.
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from mcp import MCPError
from mcp.types import CallToolResult

# The JSON-RPC range left to implementations is -32000..-32019; -32020 on is
# the MCP specification's own (mcp_types.jsonrpc).
_REFUSED = -32010
_UPSTREAM_FAILED = -32011
_OUTCOME_UNKNOWN = -32012


class Outcome(StrEnum):
    # Refused, or failed before it was sent to the server. The tool did not run.
    NOT_SENT = "not_sent"
    # The server answered with an error, or a read ran out of retries.
    FAILED = "failed"
    # A write was sent and nothing confirms its result: it may have run.
    UNKNOWN = "unknown"


class GatewayError(Exception):
    """A call the gateway did not complete."""

    outcome: ClassVar[Outcome] = Outcome.NOT_SENT
    reason: ClassVar[str]
    code: ClassVar[int] = _REFUSED
    message: ClassVar[str]

    def __init__(self) -> None:
        super().__init__(self.message)

    @classmethod
    def data(cls) -> dict[str, str]:
        return {"outcome": cls.outcome.value, "reason": cls.reason}

    def to_mcp_error(self) -> MCPError:
        return MCPError(code=self.code, message=self.message, data=self.data())


class UnknownServerError(GatewayError):
    reason = "unknown_server"
    message = "This MCP server is not registered."


class UnknownToolError(GatewayError):
    reason = "unknown_tool"
    message = "This tool is not registered."


class NotAuthorizedError(GatewayError):
    reason = "not_authorized"
    message = "This call is not allowed."


class PolicyVersionError(GatewayError):
    """The caller decided with another version of the access policy."""

    reason = "policy_version_mismatch"
    message = "The caller and the gateway use different access policies."


class AuditUnavailableError(GatewayError):
    """The call could not be recorded, so it was not made."""

    reason = "audit_unavailable"
    message = "The call could not be recorded, so it was not sent. Try again later."


class ContentTooLargeError(GatewayError):
    reason = "content_too_large"
    message = "The arguments are too large."


class ToolQuarantinedError(GatewayError):
    """The live definition no longer matches the pinned hash, or is gone."""

    reason = "tool_quarantined"
    message = "This tool changed since it was registered and is quarantined."


class ApprovalMissingError(GatewayError):
    """A write whose token carries no approval."""

    reason = "approval_missing"
    message = "This call needs a person's approval."


class ApprovalMismatchError(GatewayError):
    """The approval is for another server, tool or other arguments."""

    reason = "approval_mismatch"
    message = "The approval is for another call."


class SendsBlockedError(GatewayError):
    """Sends are switched off: all, this server's or this tool's."""

    reason = "sends_blocked"
    message = "Sending is switched off, so the call was not sent."


class ApprovalUnavailableError(GatewayError):
    """Whether the approval was used can't be read or saved, so nothing is sent."""

    reason = "approval_unavailable"
    message = "The approval could not be checked, so the call was not sent. Try again later."


class ApprovalUsedError(GatewayError):
    """
    The approval was claimed before. This request sent nothing, but the one
    that claimed it may have.
    """

    outcome = Outcome.UNKNOWN
    reason = "approval_used"
    code = _OUTCOME_UNKNOWN
    message = "This approval was used already. Do not retry it."


class UpstreamUnavailableError(GatewayError):
    """The server could not be reached, so the call was never sent."""

    reason = "upstream_unavailable"
    code = _UPSTREAM_FAILED
    message = "The MCP server is unavailable."


class UpstreamRejectedError(GatewayError):
    """The server answered that it did not run the call."""

    outcome = Outcome.FAILED
    reason = "upstream_rejected"
    code = _UPSTREAM_FAILED
    message = "The MCP server rejected the call."


class UpstreamTimeoutError(GatewayError):
    """A read that got no usable answer, after its retries."""

    outcome = Outcome.FAILED
    reason = "upstream_timeout"
    code = _UPSTREAM_FAILED
    message = "The MCP server did not answer."


class OutcomeUnknownError(GatewayError):
    """
    A write was sent and its answer does not say it succeeded: it may have run.
    Never retried, here or by the caller.
    """

    outcome = Outcome.UNKNOWN
    reason = "outcome_unknown"
    code = _OUTCOME_UNKNOWN
    message = "The call was sent, but its outcome is unknown. Do not retry it."

    def __init__(self, answer: CallToolResult | None = None) -> None:
        super().__init__()
        # An error result, for the audit record. Never sent to the caller.
        self.answer = answer
