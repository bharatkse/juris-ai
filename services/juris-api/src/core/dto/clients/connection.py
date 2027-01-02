"""
The user's own connections to integrations (such as Gmail) and a vendor's
question to them, as the MCP gateway answers (services/mcp-gateway/README.md,
"Integrations").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from core.dto.clients.mcp import ApprovedSender


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionDTO:
    # Every connecting makes a new one, also for the same address.
    id: str
    # False: the vendor ended it, and the user has to connect again.
    active: bool
    address: str | None = None
    # A keyed hash of the address, which the gateway compares.
    account: str | None = None
    connected_at: datetime

    @property
    def sender(self) -> ApprovedSender | None:
        if not self.active or not self.account:
            return None
        return ApprovedSender(connection=self.id, account=self.account)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionStatusDTO:
    # The gateway's name of it, such as "gmail".
    integration: str
    # False: it isn't set up in the gateway.
    available: bool
    server: str | None = None
    connection: ConnectionDTO | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class StartedSignInDTO:
    # The vendor's page.
    url: str
    # Proves later that the same browser comes back. A secret.
    browser: str


@dataclass(frozen=True, slots=True, kw_only=True)
class QuestionDTO:
    """The vendor's question while it is open, or only how the send ended."""

    # A SendOutcomeEnum value; None: the gateway knows no such send.
    outcome: str | None
    title: str | None = None
    text: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AnsweredDTO:
    outcome: str | None
    # One of the gateway's reasons (gateway_client.REASONS).
    reason: str | None = None
    retry_at: datetime | None = None
