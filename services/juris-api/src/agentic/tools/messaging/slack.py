"""
Slack tools.

``slack_post`` posts one message and is gated like email_send (email.py): it
runs only with an approval token that covers the exact message. See
tools/messaging/base.py (GatedMCPTool).
"""

from __future__ import annotations

from pydantic import Field

from adapters.observability.logger import get_logger
from agentic.tools.base import Tool, ToolParams
from agentic.tools.messaging.base import GatedMCPTool

log = get_logger(__name__)

SLACK_SERVER_NAME = "slack"


class SlackPostParams(ToolParams):
    channel: str = Field(min_length=1, max_length=80, description="The Slack channel to post to.")
    text: str = Field(min_length=1, max_length=4000, description="The message text.")


class SlackPostTool(Tool, GatedMCPTool):
    """
    Post one Slack message via the Slack MCP server, only with a valid
    approval.
    """

    name = "slack_post"
    description = (
        "Post a message to a Slack channel. The user reviews and approves "
        "the exact message before it is posted."
    )

    params_model = SlackPostParams

    async def execute(
        self,
        *,
        channel: str,
        text: str,
        approval_token: str = "",
    ) -> str:
        await self._ensure_approved(
            approval_token=approval_token,
            action=self.name,
            payload={"channel": channel, "text": text},
        )

        # Never the channel: a DM channel identifies a person.
        log.info("Posting approved Slack message.")

        return await self._send(
            server_name=SLACK_SERVER_NAME,
            tool_name="chat_postMessage",
            arguments={"channel": channel, "text": text},
            approval_id=approval_token,
        )
