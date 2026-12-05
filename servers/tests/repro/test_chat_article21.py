"""
Repro: a legal turn that crosses the lifecycle clock while the model is
still deciding drops the decision and the chat persists a generic failure.

Live evidence (conversation conv_e895b71ab23b42a5a6a8626c9d91e92d, message
"what is article 21 in india?", request 9a805b9a-576e-4a14-940d-7ffc0739601f):

- Groq returned 200 for an AgentDecision at elapsed 136s (limit 120s),
  after its SDK slept 19s on a 429.
- The next line was BudgetGuard.check_time → partial_timeout.
- The orchestrator logged "without a FINAL response" and stored
  the generic execution-failed string.

That sequence is begin_decision() refusing the clock after _reason()
already returned a TOOL_CALL, before _handle_decision builds an action.
Continuation then stops on action is None, and the graph node only
materializes FINAL / NEED_INPUT, so the user never sees the timeout.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic.agents.runtime.execution import AgentExecutionResult
from agentic.agents.runtime.lifecycle.termination import (
    AgentExecutionStatus,
    TerminationReason,
)
from agentic.decisions.decision import AgentDecisionType
from agentic.decisions.schemas import AgentDecision, AgentToolCall
from agentic.execution.graph.nodes import AgentExecutionNode
from core.dto.agent import AgentContextDTO, AgentRequestDTO
from core.dto.conversation import ConversationDTO
from core.dto.message import MessageDTO
from core.dto.planning import ExecutionStepDTO
from core.enums import AgentTypeEnum, ExecutionStatusEnum, MessageRoleEnum
from tests.unit.agentic.agents.runtime.test_delegation import _llm, _Runtime

# Literal, not the production constant: this repro fails on the missing
# answer, not on an import of the fix.
TIMEOUT_ANSWER = (
    "I ran out of time while gathering sources for this question, so I "
    "can't give a grounded answer. Please try again."
)
ARTICLE_21 = "what is article 21 in india?"
CONVERSATION_ID = "conv_e895b71ab23b42a5a6a8626c9d91e92d"


def _article_request() -> AgentRequestDTO:
    return AgentRequestDTO(
        conversation=ConversationDTO(
            messages=(
                MessageDTO(
                    role=MessageRoleEnum.USER,
                    content=ARTICLE_21,
                ),
            ),
        ),
        instruction=ARTICLE_21,
        arguments={},
        context=AgentContextDTO(
            user_id="user_acff569aa6ad441587a127951a7e2c9d",
            execution_id="evnt_repro",
            thread_id="repro-article-21",
            conversation_event_id="evnt_repro",
        ),
    )


@pytest.mark.asyncio
async def test_a_tool_decision_that_overruns_the_turn_clock_is_answered() -> None:
    """
    The model returns a tool call after the 120s turn budget has elapsed.

    The lifecycle must end PARTIAL / partial_timeout, and the graph update
    must carry the timeout message so the chat does not fall through to
    the generic "something went wrong" string.
    """

    runtime = _Runtime(legal=_llm(), contract=_llm())
    handle = await runtime.execution.start(
        agent_id="legal",
        request=_article_request(),
    )

    async def _reason(*, request, context=()):
        # The Groq 429 retry returned after the turn clock had elapsed.
        handle.state.started_at = datetime.now(UTC) - timedelta(seconds=10_000)
        return AgentDecision(
            decision_type=AgentDecisionType.TOOL_CALL,
            tool_call=AgentToolCall(
                tool_name="case_search",
                parameters={"query": ARTICLE_21},
            ),
        )

    handle._agent._reason = _reason  # type: ignore[method-assign]

    initial: AgentExecutionResult = await handle.reason()
    continued = await runtime.continuation.execute(
        handle=handle,
        initial_result=initial,
    )

    assert handle.state.status is AgentExecutionStatus.PARTIAL
    assert handle.state.termination_reason is TerminationReason.PARTIAL_TIMEOUT
    assert continued.result.action is None
    assert continued.result.status is ExecutionStatusEnum.PARTIAL
    assert handle.state.partial_response == TIMEOUT_ANSWER

    update = AgentExecutionNode._to_graph_update(
        handle=handle,
        result=continued.result,
        action=continued.action,
        evaluation_summary=None,
        step=ExecutionStepDTO(
            id="step-1",
            agent=AgentTypeEnum.LEGAL,
            instruction=ARTICLE_21,
            depends_on=(),
            stage=1,
            arguments={"conversation_id": CONVERSATION_ID},
        ),
    )

    (artifact,) = update["memory_updates"]
    assert artifact["value"].content == TIMEOUT_ANSWER
    assert artifact["value"].metadata["termination_reason"] == "partial_timeout"
