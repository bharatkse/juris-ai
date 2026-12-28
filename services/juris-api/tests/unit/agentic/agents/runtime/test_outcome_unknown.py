"""
Only a tool call whose outcome is unknown ends the step and tells the user;
after "not sent" or "failed" the agent carries on.

It may have run, so the model gets no further turn in which it could propose
the same call again. Real: ToolExecutionService, the continuation loop and
the lifecycle; only the LLM and the tool's MCP hop are scripted.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from agentic.agents.runtime.continuation import AgentContinuationService
from agentic.agents.runtime.lifecycle.termination import TerminationReason, message_for
from agentic.tools.result import NOT_SENT_KEY, OUTCOME_UNKNOWN_KEY, ToolResult
from core.dto.clients.mcp import MCPCallOutcome
from core.exceptions.mcp import MCPOutcomeUnknownError, MCPToolCallError
from tests.unit.agentic.agents.runtime.test_recoverable_errors import (
    Harness,
    _final,
    _request,
    _tool_call,
)

MESSAGE = message_for(TerminationReason.OUTCOME_UNKNOWN)


def _harness(error: Exception) -> Harness:
    harness = Harness([_tool_call("retriever"), _final()])
    tool = harness.continuation._tool_execution_service._tool_registry.resolve(key="retriever")
    tool.execute = AsyncMock(side_effect=error)  # type: ignore[method-assign]
    harness.tool = tool  # type: ignore[attr-defined]
    return harness


def _assert_stopped(harness: Harness, handle: Any, result: Any) -> None:
    assert harness.llm.generate_structured.await_count == 1, "the model was asked again"
    assert handle.state.termination_reason is TerminationReason.OUTCOME_UNKNOWN
    assert handle.state.partial_response == MESSAGE
    assert result.tool_results[-1].execution_metadata[OUTCOME_UNKNOWN_KEY] is True


async def test_the_step_ends_and_the_call_is_not_repeated() -> None:
    harness = _harness(MCPOutcomeUnknownError(message="sent, no answer"))

    handle, result = await harness.run()

    _assert_stopped(harness, handle, result)
    harness.tool.execute.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("outcome", "told"),
    [
        (MCPCallOutcome.NOT_SENT, "was not sent, so nothing was changed"),
        (MCPCallOutcome.FAILED, "failed while running"),
        (None, "failed while running"),
    ],
)
async def test_not_sent_and_failed_go_back_to_the_model(
    outcome: MCPCallOutcome | None, told: str
) -> None:
    harness = _harness(MCPToolCallError("refused", outcome=outcome))

    handle, result = await harness.run()

    # Marked only when sure: an approved send with this mark may be sent again.
    marked = NOT_SENT_KEY in result.tool_results[0].execution_metadata
    assert marked is (outcome is MCPCallOutcome.NOT_SENT)
    assert harness.llm.generate_structured.await_count == 2
    second = harness.llm.generate_structured.await_args_list[1].kwargs["request"]
    assert told in " ".join(message.content for message in second.messages)
    assert handle.state.termination_reason is not TerminationReason.OUTCOME_UNKNOWN


async def test_an_approved_send_that_comes_back_unknown_ends_the_step() -> None:
    """The gated path: the result arrives through the approval resume."""

    stored = ToolResult(
        tool_name="retriever",
        success=False,
        content="",
        execution_metadata={OUTCOME_UNKNOWN_KEY: True},
        error="unknown",
    ).to_dict()

    async def resumed(self: Any, *, handle: Any, action: Any) -> ToolResult:
        return ToolResult.from_dict(stored)

    harness = Harness([_tool_call("retriever"), _final()])
    with patch.object(AgentContinuationService, "_execute_tool", resumed):
        handle, result = await harness.run()

    _assert_stopped(harness, handle, result)


async def test_no_budget_message_can_hide_it() -> None:
    harness = _harness(MCPOutcomeUnknownError(message="sent, no answer"))
    handle = await harness.execution.start(
        agent_id="legal",
        request=_request(),
    )
    handle.lifecycle.set_partial_response("Something the model said earlier.")
    initial = await handle.reason()
    result = await harness.continuation.execute(handle=handle, initial_result=initial)

    _assert_stopped(harness, handle, result)


def test_the_message_tells_the_user_to_check() -> None:
    assert "may already have been completed" in MESSAGE
    assert "check before trying again" in MESSAGE.lower()
