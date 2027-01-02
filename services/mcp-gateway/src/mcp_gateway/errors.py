"""
Why the gateway refused or failed a call.

Every error carries an ``outcome``, which says whether the tool may have run,
and a ``reason``, which says why. Both go to the caller in ``error.data`` and
to the log. A client acts on the outcome alone; the reason is for people.
Messages hold no arguments, tokens or upstream text.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from mcp import MCPError
from mcp.types import CallToolResult

# The JSON-RPC range left to implementations is -32000..-32019; -32020 on is
# the MCP specification's own (mcp_types.jsonrpc).
_REFUSED = -32010
_UPSTREAM_FAILED = -32011
_OUTCOME_UNKNOWN = -32012
_NEEDS_CONFIRMATION = -32013


class Outcome(StrEnum):
    # Refused, or failed before it was sent to the server. The tool did not run.
    NOT_SENT = "not_sent"
    # The server answered with an error, or a read ran out of retries.
    FAILED = "failed"
    # The server asks the user to confirm. The tool did not run.
    NEEDS_CONFIRMATION = "needs_confirmation"
    # A write was sent and nothing confirms its result: it may have run.
    UNKNOWN = "unknown"


class GatewayError(Exception):
    """A call the gateway did not complete."""

    outcome: ClassVar[Outcome] = Outcome.NOT_SENT
    reason: str
    code: ClassVar[int] = _REFUSED
    message: ClassVar[str]

    def __init__(self) -> None:
        super().__init__(self.message)

    def data(self) -> dict[str, str]:
        return {"outcome": self.outcome.value, "reason": self.reason}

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


# --- Integrations. The reasons are the same for every vendor; juris-api has words
# for each. All but the last three are found before anything is sent.


class ConnectionMissingError(GatewayError):
    """The approved connection was ended, by the user or by the vendor."""

    reason = "connection_ended"
    message = "The connection has ended, so the call was not sent."


class ConnectionChangedError(GatewayError):
    """The user has another connection than the one they approved."""

    reason = "connection_changed"
    message = "The connection changed since the approval, so the call was not sent."


class ConnectionUnavailableError(GatewayError):
    """The vendor's token service or our own store: nothing is wrong with the connection."""

    reason = "connection_unavailable"
    message = "The connection can't be used right now, so the call was not sent."


class MessageInvalidError(GatewayError):
    reason = "message_invalid"
    message = "The message can't be sent like this."


class RecipientNotAllowedError(GatewayError):
    reason = "recipient_not_allowed"
    message = "A recipient is not on the list of allowed addresses."


class RecipientIsSenderError(GatewayError):
    """Google sends these without asking, so they never get there."""

    reason = "recipient_is_sender"
    message = "The message is to the sending account itself."


class RequestBudgetError(GatewayError):
    reason = "vendor_day_limit"
    message = "The daily limit of requests to the vendor is reached."

    def __init__(self, retry_at: datetime) -> None:
        super().__init__()
        self.retry_at = retry_at

    def data(self) -> dict[str, str]:
        return {**super().data(), "retry_at": self.retry_at.isoformat()}


class RequestCountError(GatewayError):
    reason = "vendor_count_unavailable"
    message = "Requests to the vendor can't be counted, so the call was not sent."


class ConfirmationMismatchError(GatewayError):
    """The vendor asked about something else than the approved message."""

    reason = "confirmation_mismatch"
    message = "The vendor's question doesn't match the approved message. Nothing was sent."


class AskedAgainError(GatewayError):
    reason = "asked_again"
    message = "The vendor asked once more instead of sending."


class DeclinedError(GatewayError):
    """The vendor's documented answer to "no"."""

    reason = "user_declined"
    message = "The user declined. Nothing was sent."


class AdminBlockedError(GatewayError):
    """A rule of the user's own administrator at the vendor."""

    reason = "vendor_admin_blocked"
    message = "The user's administrator doesn't allow this. Nothing was sent."


class VendorBlockedError(GatewayError):
    reason = "vendor_blocked"
    message = "The vendor blocked the call. Nothing was sent."


class ConfirmationNeededError(GatewayError):
    outcome = Outcome.NEEDS_CONFIRMATION
    reason = "needs_confirmation"
    code = _NEEDS_CONFIRMATION
    message = "The vendor asks the user to confirm. Nothing has been sent yet."
