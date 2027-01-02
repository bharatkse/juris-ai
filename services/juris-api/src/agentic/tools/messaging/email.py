"""
Email tools.

``email`` reads mail and is ungated (same treatment as search tools).
``email_send`` sends one email and is gated: it is in GATED_TOOLS, so an
agent's call pauses for human approval, and the parameters the agent
proposed are the draft the human reviews (and may edit). After approval,
the resume path runs the tool with the approval id as its token, and the
tool sends only if the token covers this exact draft (see
tools/messaging/base.py, GatedMCPTool).
"""

from __future__ import annotations

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

from adapters.observability.logger import get_logger
from agentic.tools.base import Tool, ToolParams
from agentic.tools.messaging.base import GatedMCPTool, MCPMessagingTool

log = get_logger(__name__)

GMAIL_SERVER_NAME = "gmail"

# The same rule as the MCP gateway's (mcp_gateway/google/oauth.py): plain ASCII,
# so no look-alike letter and no display name. A plain str, not EmailStr: the
# approved draft is compared to the sent one field by field, so the address must
# not be normalized in between.
_DOMAIN_PART = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_EMAIL_ADDRESS = rf"^[A-Za-z0-9.!#$%&'*+/=?^_`{{|}}~-]+@{_DOMAIN_PART}(?:\.{_DOMAIN_PART})+$"
_MAX_COPIES = 10
_CONTROLS = frozenset({"Cc", "Zl", "Zp", "Cs"})

EmailAddress = Annotated[str, StringConstraints(pattern=_EMAIL_ADDRESS, max_length=254)]


def _no_controls(text: str) -> str:
    """A line break in a subject could add a header."""

    if any(unicodedata.category(char) in _CONTROLS for char in text):
        raise ValueError("has a line break or a control character")
    return text


def _only_line_breaks(text: str) -> str:
    if any(unicodedata.category(char) in _CONTROLS and char not in "\n\t" for char in text):
        raise ValueError("has a control character")
    return text


class EmailParams(ToolParams):
    query: str = Field(min_length=1, description="Which emails to read (mail search query).")
    limit: int = Field(default=10, ge=1, le=20, description="How many emails to return.")


class EmailSendParams(ToolParams):
    to: EmailAddress = Field(description="Recipient email address.")
    cc: list[EmailAddress] = Field(
        default_factory=list,
        max_length=_MAX_COPIES,
        description="Addresses that get a copy. Only if the user asked for it.",
    )
    bcc: list[EmailAddress] = Field(
        default_factory=list,
        max_length=_MAX_COPIES,
        description="Addresses that get a hidden copy. Only if the user asked for it.",
    )
    subject: Annotated[str, AfterValidator(_no_controls)] = Field(
        min_length=1, max_length=200, description="Subject line."
    )
    body: Annotated[str, AfterValidator(_only_line_breaks)] = Field(
        min_length=1, max_length=10000, description="Plain-text message body."
    )


class EmailTool(Tool, MCPMessagingTool):
    """
    Read email via the Gmail MCP server.
    """

    name = "email"
    description = "Search and read the user's email. Does not send."

    params_model = EmailParams

    async def read(self, *, query: str, limit: int = 10) -> str:
        log.debug("EmailTool.read(limit=%d, query_length=%d).", limit, len(query))

        return await self._call_mcp(
            server_name=GMAIL_SERVER_NAME,
            tool_name="search_messages",
            arguments={"query": query, "max_results": limit},
            failure_message="Email search failed.",
        )

    async def execute(self, *, query: str, limit: int = 10) -> str:
        return await self.read(query=query, limit=limit)


class EmailSendTool(Tool, GatedMCPTool):
    """
    Send one email via the Gmail MCP server, only with a valid approval.
    """

    name = "email_send"
    description = (
        "Send an email. The user reviews and approves the exact message " "before it is sent."
    )

    params_model = EmailSendParams

    async def execute(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        approval_token: str = "",
        **copies: list[str],
    ) -> str:
        """``copies``: cc and bcc, each only if it is part of the approved draft."""

        await self._ensure_approved(
            approval_token=approval_token,
            action=self.name,
            payload={"to": to, "subject": subject, "body": body, **copies},
        )

        # Never the recipient: an address is personal data.
        log.info("Sending approved email.")

        return await self._send(
            server_name=GMAIL_SERVER_NAME,
            tool_name="send_message",
            # As Google's server takes them.
            arguments={
                "to": [to],
                "subject": subject,
                "body": body,
                **{name: addresses for name, addresses in copies.items() if addresses},
            },
            approval_id=approval_token,
        )
