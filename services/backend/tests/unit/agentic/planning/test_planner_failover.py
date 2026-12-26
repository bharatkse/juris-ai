"""
The planner fails over from the local model to a second provider
(PLANNER_FAILOVER_PROVIDER, Groq by default): when the local call times out
(PLANNER_TIMEOUT_S) or fails, the plan is asked once of the failover client,
within what is left of the request's deadline. No time left means no second
call and 504 PLANNING_TIMEOUT, as does either call timing out. Both
providers failing with an error before that is 503 PLANNING_UNAVAILABLE,
with Retry-After. With no failover client, a local timeout is 504 and a
local error 503, the same as with failover.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from agentic.planning import llm_planner
from agentic.planning.llm_planner import LLMPlanGenerator
from core.deadline import deadline_within
from core.exceptions.client import (
    ClientConnectionError,
    ClientOutputTruncatedError,
    ClientProviderError,
)
from core.exceptions.planning import PlanningTimeoutError, PlanningUnavailableError
from core.exceptions.rate_limit import RequestTokenQuotaExceededError
from tests.builders.agentic.planning import (
    build_execution_plan_response,
    build_planning_request,
)


async def _hang(**_kwargs):
    await asyncio.Event().wait()


def _client(provider: str, **generate) -> MagicMock:
    client = MagicMock()
    client.provider = provider
    client.generate_structured = AsyncMock(**generate)
    return client


def _generator(
    primary: MagicMock,
    fallback: MagicMock | None,
    prompt_builder: Mock,
    catalog: Mock,
    *,
    timeout: float = 30,
    min_fallback_seconds: float = 0.1,
) -> LLMPlanGenerator:
    return LLMPlanGenerator(
        llm_client=primary,
        fallback_llm_client=fallback,
        prompt_builder=prompt_builder,
        capability_catalog=catalog,
        timeout_seconds=timeout,
        min_fallback_seconds=min_fallback_seconds,
    )


@pytest.mark.parametrize(
    "primary_failure",
    [
        {"side_effect": ClientConnectionError()},
        {"side_effect": ClientProviderError(message="model not found")},
        {"side_effect": ClientOutputTruncatedError()},
        {"side_effect": _hang},
    ],
    ids=["connection error", "provider error", "truncated", "timeout"],
)
async def test_a_failed_local_plan_is_asked_of_the_failover_provider(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock, primary_failure: dict
) -> None:
    plan = build_execution_plan_response()
    local = _client("local", **primary_failure)
    groq = _client("groq", return_value=plan)
    generator = _generator(local, groq, mock_prompt_builder, mock_capability_catalog, timeout=0.2)

    with (
        deadline_within(10),
        patch.object(llm_planner.metrics, "record_llm_failover") as record,
    ):
        result = await generator.generate(request=build_planning_request())

    assert result.intent == plan.intent
    local.generate_structured.assert_awaited_once()
    groq.generate_structured.assert_awaited_once()
    assert record.call_args.kwargs["primary"] == "local"
    assert record.call_args.kwargs["fallback"] == "groq"
    assert record.call_args.kwargs["outcome"] == "attempted"


async def test_both_providers_failing_is_a_planning_timeout(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    local = _client("local", side_effect=_hang)
    groq = _client("groq", side_effect=_hang)
    generator = _generator(local, groq, mock_prompt_builder, mock_capability_catalog, timeout=0.2)

    started = time.monotonic()
    with deadline_within(0.6), pytest.raises(PlanningTimeoutError) as caught:
        await generator.generate(request=build_planning_request())

    assert time.monotonic() - started < 1.5
    assert caught.value.status_code == 504
    groq.generate_structured.assert_awaited_once()


async def test_both_providers_erroring_is_planning_unavailable(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    local = _client("local", side_effect=ClientConnectionError())
    groq = _client("groq", side_effect=ClientProviderError(message="503 from provider"))
    generator = LLMPlanGenerator(
        llm_client=local,
        fallback_llm_client=groq,
        prompt_builder=mock_prompt_builder,
        capability_catalog=mock_capability_catalog,
        min_fallback_seconds=0.1,
        unavailable_retry_after_seconds=17,
    )

    with deadline_within(10), pytest.raises(PlanningUnavailableError) as caught:
        await generator.generate(request=build_planning_request())

    assert caught.value.status_code == 503
    assert caught.value.error_code == "PLANNING_UNAVAILABLE"
    assert caught.value.headers == {"Retry-After": "17"}
    assert caught.value.details == {"retry_after_seconds": 17}


@pytest.mark.parametrize(
    ("primary_failure", "fallback_failure"),
    [
        ({"side_effect": _hang}, {"side_effect": ClientConnectionError()}),
        ({"side_effect": ClientConnectionError()}, {"side_effect": _hang}),
    ],
    ids=["local timed out, groq errored", "local errored, groq timed out"],
)
async def test_a_timeout_on_either_provider_is_still_a_planning_timeout(
    mock_prompt_builder: Mock,
    mock_capability_catalog: Mock,
    primary_failure: dict,
    fallback_failure: dict,
) -> None:
    local = _client("local", **primary_failure)
    groq = _client("groq", **fallback_failure)
    generator = _generator(local, groq, mock_prompt_builder, mock_capability_catalog, timeout=0.2)

    with deadline_within(0.6), pytest.raises(PlanningTimeoutError) as caught:
        await generator.generate(request=build_planning_request())

    assert caught.value.status_code == 504


async def test_no_time_left_means_no_failover_call(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    local = _client("local", side_effect=ClientConnectionError())
    groq = _client("groq", return_value=build_execution_plan_response())
    generator = _generator(
        local, groq, mock_prompt_builder, mock_capability_catalog, min_fallback_seconds=5
    )

    with deadline_within(1), pytest.raises(PlanningTimeoutError):
        await generator.generate(request=build_planning_request())

    groq.generate_structured.assert_not_awaited()


async def test_a_request_token_quota_refusal_is_not_failed_over(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    """The user's per-request quota: another provider would be refused too."""

    refusal = RequestTokenQuotaExceededError(quota=10, used=0, requested=20)
    local = _client("local", side_effect=refusal)
    groq = _client("groq", return_value=build_execution_plan_response())
    generator = _generator(local, groq, mock_prompt_builder, mock_capability_catalog)

    with deadline_within(10), pytest.raises(RequestTokenQuotaExceededError):
        await generator.generate(request=build_planning_request())

    groq.generate_structured.assert_not_awaited()


@pytest.mark.parametrize(
    "error",
    [ClientConnectionError(), ClientProviderError(message="model not found")],
    ids=["connection error", "provider error"],
)
async def test_without_failover_a_local_error_is_planning_unavailable(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock, error: Exception
) -> None:
    """The only provider errored: the same 503 as both providers erroring."""

    local = _client("local", side_effect=error)
    generator = LLMPlanGenerator(
        llm_client=local,
        fallback_llm_client=None,
        prompt_builder=mock_prompt_builder,
        capability_catalog=mock_capability_catalog,
        unavailable_retry_after_seconds=17,
    )

    with pytest.raises(PlanningUnavailableError) as caught:
        await generator.generate(request=build_planning_request())

    assert caught.value.status_code == 503
    assert caught.value.headers == {"Retry-After": "17"}
    assert caught.value.details == {"retry_after_seconds": 17}
    assert caught.value.__cause__ is error


async def test_without_failover_a_local_timeout_is_a_planning_timeout(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    local = _client("local", side_effect=_hang)
    generator = _generator(local, None, mock_prompt_builder, mock_capability_catalog, timeout=0.2)

    with pytest.raises(PlanningTimeoutError):
        await generator.generate(request=build_planning_request())


# def test_planner_settings_defaults() -> None:
#     settings = LLMSettings()

#     assert settings.PLANNER_TIMEOUT_S == 45
#     assert settings.PLANNER_FAILOVER_PROVIDER == "groq"
#     assert settings.PLANNER_UNAVAILABLE_RETRY_AFTER_S == 30
#     assert LLMSettings(PLANNER_FAILOVER_PROVIDER="").PLANNER_FAILOVER_PROVIDER == ""


async def test_the_local_call_leaves_the_answer_reserve_of_the_deadline(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    """
    turn.answer_reserve_s: planning (the local call, then the failover)
    leaves the answer its reserve. Before it, a CPU-host plan with history
    used the whole planner timeout, the failover took most of the rest, and
    the answer ran out of time (EXECUTION_TIMEOUT, 2026-12-07).
    """

    plan = build_execution_plan_response()
    failover_deadline: list[float] = []

    async def failover(**_kwargs):
        remaining = llm_planner.remaining_seconds()
        assert remaining is not None
        failover_deadline.append(remaining)
        return plan

    local = _client("local", side_effect=_hang)
    groq = _client("groq", side_effect=failover)
    generator = LLMPlanGenerator(
        llm_client=local,
        fallback_llm_client=groq,
        prompt_builder=mock_prompt_builder,
        capability_catalog=mock_capability_catalog,
        min_fallback_seconds=0.2,
        routing=lambda: llm_planner.PlannerRouting(
            local_only=False,
            use_fallback=True,
            timeout_seconds=30,
            answer_reserve_seconds=1.0,
        ),
    )

    started = time.monotonic()
    with deadline_within(2.0):
        result = await generator.generate(request=build_planning_request())
        left_for_answer = llm_planner.remaining_seconds()

    assert result.steps
    # The local call got 2.0 - 1.0 - 0.2 s, not the 30 s planner timeout...
    assert time.monotonic() - started < 1.0
    # ...the failover its minimum, not the answer's reserve...
    assert 0 < failover_deadline[0] <= 0.25
    # ...and the answer still has its reserve.
    assert left_for_answer is not None and left_for_answer > 0.95


async def test_with_no_time_beyond_the_reserve_the_local_call_is_not_waited_on(
    mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    plan = build_execution_plan_response()
    local = _client("local", side_effect=_hang)
    groq = _client("groq", return_value=plan)
    generator = LLMPlanGenerator(
        llm_client=local,
        fallback_llm_client=groq,
        prompt_builder=mock_prompt_builder,
        capability_catalog=mock_capability_catalog,
        min_fallback_seconds=0.1,
        routing=lambda: llm_planner.PlannerRouting(
            local_only=False,
            use_fallback=True,
            timeout_seconds=30,
            answer_reserve_seconds=5,
        ),
    )

    started = time.monotonic()
    with deadline_within(2.0):
        await generator.generate(request=build_planning_request())

    assert time.monotonic() - started < 0.5
    groq.generate_structured.assert_awaited_once()
