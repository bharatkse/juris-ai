"""
Messaging tools: reading is ungated; sending is a separate, gated tool
that reaches the MCP server only with an approval token its verifier
accepts for the exact payload.

Before this split, email/slack were one tool each whose execute() was the
read path, so an "approved send" ran a mail search and nothing was ever
sent (review S4).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.registry.tool import ToolRegistry
from agentic.tools.constants import GATED_TOOLS
from agentic.tools.messaging.base import DenyAllApprovalVerifier
from agentic.tools.messaging.email import EmailSendTool, EmailTool
from agentic.tools.messaging.slack import SlackPostTool, SlackTool
from agentic.tools.result import NOT_SENT_KEY, OUTCOME_UNKNOWN_KEY, REFUSED_KEY
from agentic.tools.runtime.invocation import ToolExecutionService
from core.constants import NOT_SENT_REASON_KEY
from core.dto.clients.mcp import ApprovedSender, MCPCallOutcome, MCPToolCallResult
from core.enums import NotSentReasonEnum
from core.exceptions.mcp import (
    MCPConnectionError,
    MCPOutcomeUnknownError,
    MCPServerNotConfiguredError,
    MCPToolCallError,
)

DRAFT = {"to": "client@example.org", "subject": "Notice", "body": "Please sign."}
TOKEN = "appr_" + "a" * 32


def _mcp_registry() -> MagicMock:
    registry = MagicMock()
    registry.call_tool = AsyncMock(
        side_effect=lambda *,
        server_name,
        tool_name,
        arguments,
        approval_id=None,
        sender=None: MCPToolCallResult(
            tool_name=tool_name,
            server_name=server_name,
            is_error=False,
            content=[{"type": "text", "text": f"{tool_name} ok"}],
        )
    )
    return registry


class ExactPayloadVerifier:
    """Approves TOKEN for one tool and one payload only."""

    def __init__(self, *, action: str, payload: dict, sender: ApprovedSender | None = None) -> None:
        self.action = action
        self.payload = payload
        self.sender = sender

    async def is_approved(self, *, token: str, action: str, payload: dict) -> bool:
        return token == TOKEN and action == self.action and payload == self.payload

    async def sender_of(self, *, token: str) -> ApprovedSender | None:
        return self.sender


def test_only_the_send_tools_are_gated() -> None:
    assert GATED_TOOLS == frozenset({"email_send", "slack_post"})


async def test_email_read_tool_only_searches() -> None:
    registry = _mcp_registry()

    await EmailTool(mcp_registry=registry).execute(query="case 84021", limit=5)

    registry.call_tool.assert_awaited_once_with(
        server_name="gmail",
        tool_name="search_messages",
        arguments={"query": "case 84021", "max_results": 5},
    )


async def test_slack_read_tool_only_reads() -> None:
    registry = _mcp_registry()

    await SlackTool(mcp_registry=registry).execute(channel="#legal")

    assert registry.call_tool.await_args.kwargs["tool_name"] == "conversations_history"


@pytest.mark.parametrize("token", ["", "any-token", TOKEN])
async def test_email_send_is_denied_without_reaching_mcp(token: str) -> None:
    registry = _mcp_registry()
    tool = EmailSendTool(mcp_registry=registry, approval_service=DenyAllApprovalVerifier())

    with pytest.raises(PermissionError):
        await tool.execute(**DRAFT, approval_token=token)

    registry.call_tool.assert_not_awaited()


async def test_slack_post_is_denied_without_reaching_mcp() -> None:
    registry = _mcp_registry()
    tool = SlackPostTool(mcp_registry=registry, approval_service=DenyAllApprovalVerifier())

    with pytest.raises(PermissionError):
        await tool.execute(channel="#legal", text="hi", approval_token=TOKEN)

    registry.call_tool.assert_not_awaited()


async def test_approved_email_is_sent_exactly_as_approved() -> None:
    registry = _mcp_registry()
    tool = EmailSendTool(
        mcp_registry=registry,
        approval_service=ExactPayloadVerifier(action="email_send", payload=DRAFT),
    )

    result = await tool.execute(**DRAFT, approval_token=TOKEN)

    assert result == "send_message ok"
    registry.call_tool.assert_awaited_once_with(
        server_name="gmail",
        tool_name="send_message",
        arguments={**DRAFT, "to": [DRAFT["to"]]},
        approval_id=TOKEN,
        sender=None,
    )


async def test_approved_slack_message_is_posted() -> None:
    registry = _mcp_registry()
    message = {"channel": "#legal", "text": "Filed."}
    tool = SlackPostTool(
        mcp_registry=registry,
        approval_service=ExactPayloadVerifier(action="slack_post", payload=message),
    )

    await tool.execute(**message, approval_token=TOKEN)

    registry.call_tool.assert_awaited_once_with(
        server_name="slack",
        tool_name="chat_postMessage",
        arguments=message,
        approval_id=TOKEN,
        sender=None,
    )


@pytest.mark.parametrize(
    ("answer", "mark"),
    [
        # Nothing reached the server.
        (MCPConnectionError(message="refused"), NOT_SENT_KEY),
        (MCPServerNotConfiguredError(message="gmail"), NOT_SENT_KEY),
        (MCPToolCallError("down", outcome=MCPCallOutcome.NOT_SENT), NOT_SENT_KEY),
        # The gateway is sure; a server called directly never is.
        (MCPToolCallError("no such tool", outcome=MCPCallOutcome.FAILED), REFUSED_KEY),
        (MCPToolCallError("failed"), OUTCOME_UNKNOWN_KEY),
        (MCPOutcomeUnknownError(message="sent"), OUTCOME_UNKNOWN_KEY),
        (ConnectionResetError("closing"), OUTCOME_UNKNOWN_KEY),
        (
            MCPToolCallResult(tool_name="t", server_name="s", is_error=True, content=[]),
            OUTCOME_UNKNOWN_KEY,
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else type(value).__name__,
)
@pytest.mark.parametrize("tool", ["email_send", "slack_post"])
async def test_a_failed_send_says_what_is_known_about_it(
    answer: Exception | MCPToolCallResult, mark: str, tool: str
) -> None:
    registry = MagicMock(call_tool=AsyncMock(side_effect=[answer]))
    payload = DRAFT if tool == "email_send" else {"channel": "#legal", "text": "Filed."}
    verifier = ExactPayloadVerifier(action=tool, payload=payload)
    tools = ToolRegistry()
    for send_tool in (EmailSendTool, SlackPostTool):
        tools.register(component=send_tool(mcp_registry=registry, approval_service=verifier))

    result = await ToolExecutionService(tool_registry=tools).execute(
        tool_name=tool, parameters=payload, approval_token=TOKEN
    )

    assert not result.success
    marks = {NOT_SENT_KEY, REFUSED_KEY, OUTCOME_UNKNOWN_KEY} & result.execution_metadata.keys()
    assert marks == {mark}
    registry.call_tool.assert_awaited_once()


@pytest.mark.parametrize("reason", [None, NotSentReasonEnum.APPROVAL_UNAVAILABLE])
async def test_the_reason_it_was_held_back_is_passed_on(reason: NotSentReasonEnum | None) -> None:
    error = MCPToolCallError("no", outcome=MCPCallOutcome.NOT_SENT, reason=reason)
    service = _service(
        MagicMock(call_tool=AsyncMock(side_effect=error)),
        ExactPayloadVerifier(action="email_send", payload=DRAFT),
    )

    result = await service.execute(tool_name="email_send", parameters=DRAFT, approval_token=TOKEN)

    assert result.execution_metadata.get(NOT_SENT_REASON_KEY) == (reason.value if reason else None)


async def test_a_read_that_answers_with_an_error_is_unchanged() -> None:
    error = MCPToolCallResult(tool_name="t", server_name="s", is_error=True, content=[])
    registry = MagicMock(call_tool=AsyncMock(return_value=error))

    assert await EmailTool(mcp_registry=registry).execute(query="x") == "Email search failed."


async def test_a_changed_draft_is_not_sent() -> None:
    registry = _mcp_registry()
    tool = EmailSendTool(
        mcp_registry=registry,
        approval_service=ExactPayloadVerifier(action="email_send", payload=DRAFT),
    )

    with pytest.raises(PermissionError):
        await tool.execute(**{**DRAFT, "to": "attacker@example.org"}, approval_token=TOKEN)

    registry.call_tool.assert_not_awaited()


def _service(registry: MagicMock, verifier) -> ToolExecutionService:
    tools = ToolRegistry()
    tools.register(component=EmailSendTool(mcp_registry=registry, approval_service=verifier))
    return ToolExecutionService(tool_registry=tools)


async def test_execution_service_passes_the_approval_token_to_a_send_tool() -> None:
    registry = _mcp_registry()
    service = _service(registry, ExactPayloadVerifier(action="email_send", payload=DRAFT))

    result = await service.execute(tool_name="email_send", parameters=DRAFT, approval_token=TOKEN)

    assert result.success is True
    registry.call_tool.assert_awaited_once()


async def test_an_ordinary_call_to_a_send_tool_sends_nothing() -> None:
    """
    Without the resume path's token (e.g. a call that bypassed the gate),
    the send tool refuses and the MCP server is never reached.
    """

    registry = _mcp_registry()
    service = _service(registry, ExactPayloadVerifier(action="email_send", payload=DRAFT))

    result = await service.execute(tool_name="email_send", parameters=DRAFT)

    assert result.success is False
    assert result.execution_metadata[REFUSED_KEY] is True
    registry.call_tool.assert_not_awaited()


async def test_the_model_cannot_supply_its_own_approval_token() -> None:
    registry = _mcp_registry()
    service = _service(registry, ExactPayloadVerifier(action="email_send", payload=DRAFT))

    result = await service.execute(
        tool_name="email_send",
        parameters={**DRAFT, "approval_token": TOKEN},
    )

    assert result.success is False
    assert result.execution_metadata["error_type"] == "InvalidParameters"
    registry.call_tool.assert_not_awaited()


@pytest.mark.parametrize(
    "parameters",
    [
        {**DRAFT, "to": "not-an-address"},
        {**DRAFT, "subject": ""},
        {"to": DRAFT["to"], "subject": "Notice"},
    ],
)
def test_check_parameters_rejects_a_malformed_draft(parameters: dict) -> None:
    service = _service(_mcp_registry(), DenyAllApprovalVerifier())

    result = service.check_parameters(tool_name="email_send", parameters=parameters)

    assert result is not None
    assert result.execution_metadata["error_type"] == "InvalidParameters"


def test_check_parameters_accepts_a_valid_draft() -> None:
    service = _service(_mcp_registry(), DenyAllApprovalVerifier())

    assert service.check_parameters(tool_name="email_send", parameters=DRAFT) is None


@pytest.mark.parametrize("level", ["DEBUG", "INFO"])
async def test_no_recipient_channel_or_text_in_the_logs(
    caplog: pytest.LogCaptureFixture, level: str
) -> None:
    """An address, or the channel of a direct message, identifies a person."""

    registry = _mcp_registry()
    post = {"channel": "@asha.rao", "text": "Hearing moved to Friday."}

    with caplog.at_level(level):
        await EmailSendTool(
            mcp_registry=registry,
            approval_service=ExactPayloadVerifier(action="email_send", payload=DRAFT),
        ).execute(**DRAFT, approval_token=TOKEN)
        await SlackPostTool(
            mcp_registry=registry,
            approval_service=ExactPayloadVerifier(action="slack_post", payload=post),
        ).execute(**post, approval_token=TOKEN)
        await SlackTool(mcp_registry=registry).execute(channel="@asha.rao")
        await EmailTool(mcp_registry=registry).execute(query="from:client@example.org")

    assert registry.call_tool.await_count == 4
    for value in ("example.org", "asha.rao", "Hearing", DRAFT["subject"], DRAFT["body"]):
        assert value not in caplog.text
