"""
ROUTING_LLM_PROVIDER=local: the planner asks only the local model. When
it is unreachable, errors, returns unusable output or is too slow, the
request fails with LocalRoutingUnavailableError (503,
PLANNING_LOCAL_MODEL_UNAVAILABLE), never a silent call to another
provider. The prompt is fitted to the local model's token budget.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from adapters.clients.llm.local import strip_think
from agentic.planning.llm_planner import LLMPlanGenerator
from agentic.planning.prompts.planning import PlanningPromptBuilder
from core.dto.planning import PlanningRequestDTO
from core.enums import MessageRoleEnum
from core.exceptions.client import ClientConnectionError, ClientInvalidResponseError
from core.exceptions.planning import LocalRoutingUnavailableError
from core.models.conversation import ConversationMessageSchema
from tests.builders.agentic.planning import (
    build_execution_plan_response,
    build_planning_request,
)


def _local(**generate) -> MagicMock:
    client = MagicMock()
    client.provider = "local"
    client.model = "qwen3:8b"
    client.generate_structured = AsyncMock(**generate)
    return client


def _generator(local: MagicMock, prompt_builder: Mock, catalog: Mock, **kwargs) -> LLMPlanGenerator:
    return LLMPlanGenerator(
        llm_client=local,
        prompt_builder=prompt_builder,
        capability_catalog=catalog,
        timeout_seconds=kwargs.pop("timeout_seconds", 5),
        local_only=True,
        local_only_base_url="http://ollama:11434",
        unavailable_retry_after_seconds=7,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_a_local_plan_is_used(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    local = _local(return_value=build_execution_plan_response())

    plan = await _generator(local, mock_prompt_builder, mock_capability_catalog).generate(
        request=build_planning_request()
    )

    assert plan.steps
    local.generate_structured.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ClientConnectionError(), "unavailable"),
        (ClientInvalidResponseError(message="not JSON"), "invalid_response"),
    ],
)
async def test_a_failed_local_call_is_a_typed_error(
    error: Exception,
    reason: str,
    mock_prompt_builder: Mock,
    mock_capability_catalog: Mock,
) -> None:
    local = _local(side_effect=error)

    with pytest.raises(LocalRoutingUnavailableError) as raised:
        await _generator(local, mock_prompt_builder, mock_capability_catalog).generate(
            request=build_planning_request()
        )

    assert raised.value.reason == reason
    assert raised.value.status_code == 503
    assert raised.value.error_code == "PLANNING_LOCAL_MODEL_UNAVAILABLE"
    assert raised.value.headers == {"Retry-After": "7"}
    assert "local routing model is unavailable" in raised.value.message


@pytest.mark.asyncio
async def test_a_slow_local_call_is_cancelled_and_typed(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    async def slow(**_kwargs):
        await asyncio.sleep(5)

    local = _local(side_effect=slow)

    with pytest.raises(LocalRoutingUnavailableError) as raised:
        await _generator(
            local, mock_prompt_builder, mock_capability_catalog, timeout_seconds=0.05
        ).generate(request=build_planning_request())

    assert raised.value.reason == "timeout"
    assert "did not answer in time" in raised.value.message


def test_local_only_takes_no_fallback(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    with pytest.raises(ValueError, match="no fallback"):
        LLMPlanGenerator(
            llm_client=_local(),
            fallback_llm_client=_local(),
            prompt_builder=mock_prompt_builder,
            capability_catalog=mock_capability_catalog,
            local_only=True,
        )


def test_qwen3_think_blocks_are_stripped_before_parsing() -> None:
    raw = '<think>\nplan it\n</think>\n{"intent": "legal_research"}'

    assert strip_think(raw) == '{"intent": "legal_research"}'
    assert strip_think('{"a": 1}') == '{"a": 1}'
    assert strip_think("<think>only thinking</think>") == ""


def _long_history(turns: int) -> tuple[ConversationMessageSchema, ...]:
    return tuple(
        ConversationMessageSchema(
            role=MessageRoleEnum.USER if index % 2 == 0 else MessageRoleEnum.ASSISTANT,
            content=f"turn {index}: " + "article 21 personal liberty " * 400,
        )
        for index in range(turns)
    )


def test_with_a_budget_model_the_oldest_history_is_trimmed_to_fit() -> None:
    request = PlanningRequestDTO(message="what is article 21 in india?", history=_long_history(40))

    trimmed = PlanningPromptBuilder(budget_model="qwen3:8b").build(request=request)
    untrimmed = PlanningPromptBuilder().build(request=request)

    trimmed_history = [m.content for m in trimmed.messages if m.content.startswith("turn ")]
    assert len(untrimmed.messages) - len(trimmed.messages) == 40 - len(trimmed_history)
    assert 0 < len(trimmed_history) < 40
    # Oldest dropped first: what is left is the most recent turns.
    assert trimmed_history[-1].startswith("turn 39:")
    assert trimmed.messages[-1].content.endswith(request.message)
