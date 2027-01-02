"""
A gated send this turn already made is not proposed again
(AgentContinuationService._execute_gated_tool()). End to end, with stored
actions and real resumes: tests/e2e/test_repeated_send.py.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentic.agents.runtime.continuation import (
    ALREADY_SENT_NOTE,
    AgentContinuationService,
    _Proposals,
)
from agentic.tools.result import ALREADY_SENT_KEY
from core.dto.agent_action import AgentActionRequestDTO, SentCallDTO
from core.enums import ActionTypeEnum

DRAFTS = {
    "email_send": {"to": "a@example.com", "subject": "S", "body": "B"},
    "slack_post": {"channel": "#case", "text": "B"},
}


def _sent(tool: str, arguments: dict, *, confirmed: bool = True) -> SentCallDTO:
    return SentCallDTO(tool_name=tool, proposed=arguments, sent=arguments, confirmed=confirmed)


class Proposed(Exception):
    """interrupt() was reached: the user would get an approval card."""


def _service(sent_calls: AsyncMock | None) -> AgentContinuationService:
    return AgentContinuationService(
        tool_execution_service=MagicMock(check_parameters=MagicMock(return_value=None)),
        collaboration_bus=MagicMock(),
        answer_evaluator=AsyncMock(),
        answer_quality_policy=MagicMock(),
        agent_policy_guard=MagicMock(),
        compliance_log=AsyncMock(),
        sent_calls=sent_calls,
    )


async def _propose(service: AgentContinuationService, tool: str, parameters: dict):
    action = AgentActionRequestDTO(
        thread_id="turn-1",
        execution_id="e",
        message_id="m",
        agent_id="legal",
        tool_name=tool,
        action_type=ActionTypeEnum.SEND,
        parameters=parameters,
    )
    handle = MagicMock()
    handle.request = SimpleNamespace(context=SimpleNamespace(user_id="u"))
    with patch("langgraph.types.interrupt", side_effect=Proposed):
        return await service._execute_gated_tool(
            handle=handle, action=action, proposals=_Proposals()
        )


@pytest.mark.parametrize("tool", list(DRAFTS))
async def test_a_repeat_is_answered_without_a_card(tool: str) -> None:
    draft = DRAFTS[tool]
    sent_calls = AsyncMock(return_value=[_sent(tool, draft)])

    result = await _propose(_service(sent_calls), tool, dict(reversed(draft.items())))

    # A success: a failure would tell the user to try again.
    assert result.success
    assert result.content == ALREADY_SENT_NOTE
    assert result.execution_metadata[ALREADY_SENT_KEY] is True
    sent_calls.assert_awaited_once_with(thread_id="turn-1", user_id="u")


@pytest.mark.parametrize(
    "sent",
    [
        [],
        [_sent("email_send", {**DRAFTS["email_send"], "to": "b@example.com"})],
        [_sent("email_send", {**DRAFTS["email_send"], "body": "Other"})],
        [_sent("slack_post", DRAFTS["email_send"])],
        [_sent("email_send", DRAFTS["email_send"], confirmed=False)],
    ],
    ids=["nothing-sent", "other-recipient", "other-content", "other-tool", "not-confirmed"],
)
async def test_anything_else_is_proposed(sent: list[SentCallDTO]) -> None:
    with pytest.raises(Proposed):
        await _propose(
            _service(AsyncMock(return_value=sent)), "email_send", dict(DRAFTS["email_send"])
        )
