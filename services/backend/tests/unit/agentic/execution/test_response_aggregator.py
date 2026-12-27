"""
ResponseAggregator's termination reason: a step that ended without an
answer speaks for the whole turn, so a finished step ahead of it can't mark
the turn answered.
"""

from __future__ import annotations

import pytest

from agentic.execution.aggregation.response import ResponseAggregator
from core.dto.agent import AgentResponseDTO
from tests.builders.agentic.agent import build_agent_response

pytestmark = pytest.mark.asyncio


def _step(reason: str | None) -> AgentResponseDTO:
    return build_agent_response(
        content=f"step {reason}",
        metadata={"termination_reason": reason} if reason else {},
    )


@pytest.mark.parametrize(
    ("reasons", "expected"),
    [
        (["completed", "partial_timeout"], "partial_timeout"),
        (["partial_timeout", "completed"], "partial_timeout"),
        (["completed", "user_input_required"], "completed"),
        (["completed", "no_evidence", "partial_timeout"], "no_evidence"),
        ([None, "completed"], "completed"),
        ([None, None], None),
    ],
)
async def test_an_unanswered_step_sets_the_turns_reason(
    reasons: list[str | None], expected: str | None
) -> None:
    result = await ResponseAggregator().aggregate([_step(reason) for reason in reasons])

    assert result.response.metadata.termination_reason == expected


def _generated(agent: str, completeness: str | None) -> AgentResponseDTO:
    generation = {
        "agent": agent,
        "provider": "groq",
        "model": "m",
        "finish_reason": "stop",
        "cut_off_signals": [],
    }
    return build_agent_response(
        agent_name=agent, metadata={"completeness": completeness, "generation": generation}
    )


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ([None, None], None),
        ([None, "list_may_be_short"], "list_may_be_short"),
        (["list_may_be_short", "incomplete"], "incomplete"),
        (["incomplete", None], "incomplete"),
    ],
)
async def test_one_incomplete_step_makes_the_whole_answer_incomplete(
    steps: list[str | None], expected: str | None
) -> None:
    agents = ["legal", "contract"]
    responses = [_generated(a, c) for a, c in zip(agents, steps, strict=True)]
    metadata = (await ResponseAggregator().aggregate(responses)).response.metadata

    assert metadata.completeness == expected
    assert [generation.agent for generation in metadata.generations] == agents
