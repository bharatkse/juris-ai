"""
The planner's local-model circuit breaker: after PLANNER_CIRCUIT_FAILURES
consecutive local failures, plans go straight to the failover provider
until PLANNER_CIRCUIT_OPEN_S has passed, then the local model is tried
again.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from agentic.planning.llm_planner import LLMPlanGenerator
from core.deadline import deadline_within
from core.exceptions.client import ClientConnectionError
from tests.builders.agentic.planning import (
    build_execution_plan_response,
    build_planning_request,
)


def _client(provider: str, **generate) -> MagicMock:
    client = MagicMock()
    client.provider = provider
    client.generate_structured = AsyncMock(**generate)
    return client


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.asyncio
async def test_the_local_model_is_skipped_while_its_circuit_is_open(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    plan = build_execution_plan_response()
    local = _client("local", side_effect=ClientConnectionError())
    groq = _client("groq", return_value=plan)
    clock = _Clock()
    generator = LLMPlanGenerator(
        llm_client=local,
        fallback_llm_client=groq,
        prompt_builder=mock_prompt_builder,
        capability_catalog=mock_capability_catalog,
        timeout_seconds=5,
        min_fallback_seconds=0.1,
        circuit_failures=2,
        circuit_open_seconds=300,
        clock=clock,
    )

    with deadline_within(30):
        for _ in range(2):
            await generator.generate(request=build_planning_request())
        assert local.generate_structured.await_count == 2

        # Open: the third and fourth plans never wait on the local model.
        await generator.generate(request=build_planning_request())
        await generator.generate(request=build_planning_request())
        assert local.generate_structured.await_count == 2
        assert groq.generate_structured.await_count == 4

        # After the open period the local model is tried again.
        clock.now += 301
        local.generate_structured.side_effect = None
        local.generate_structured.return_value = plan
        await generator.generate(request=build_planning_request())
        assert local.generate_structured.await_count == 3
