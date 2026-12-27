"""
A json_object model isn't held to our schema, so its replies are only checked
when they arrive. Whatever it sends, the number of calls is bounded: these run
the real client of such a model, over a fake HTTP server that always answers
with the same bad reply, under the real agent and planner.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from adapters.clients.llm.http_client import BaseLLMClient
from agentic.execution.config import ExecutionRetryPolicy
from agentic.planning.llm_planner import LLMPlanGenerator
from config.llm_providers import llm_spec
from core.enums import ExecutionStatusEnum
from core.exceptions.planning import PlanningUnavailableError
from tests.builders.agentic.planning import build_planning_request
from tests.unit.agentic.agents.runtime.test_delegation import _llm, _Runtime
from tests.unit.agentic.agents.runtime.test_reasoning_retry import _request
from tests.unit.fixtures.adapters.clients.hosted import hosted_client
from wiring.factories.executor import build_retry_classifier

JSON_OBJECT_MODELS = [
    (entry.id, model)
    for entry in llm_spec().providers
    for model, mode in entry.model_structured_outputs().items()
    if mode == "json_object"
]


def _reply(content: str, finish_reason: str = "stop") -> httpx.Response:
    choice = {"message": {"content": content}, "finish_reason": finish_reason}
    return httpx.Response(200, json={"choices": [choice]})


REJECTED = httpx.Response(400, json={"error": {"code": "json_validate_failed", "message": "bad"}})

# reply -> HTTP requests one agent step may make in all: 3 attempts for a reply
# of the wrong shape, 2 for a decision that parses but breaks its own rules
# (asked again once), 1 for a reply that ran out of tokens; Groq's own refusal
# is sent again twice by the HTTP client and then ends the step.
BAD_REPLIES: list[tuple[str, Callable[[], httpx.Response], int]] = [
    ("not json", lambda: _reply("Section 43 says"), 3),
    ("empty", lambda: _reply(""), 3),
    ("half an object", lambda: _reply('{"decision_type": "FINAL", "final_resp'), 3),
    ("another shape", lambda: _reply('{"answer": "Section 43"}'), 3),
    ("a list", lambda: _reply("[]"), 3),
    ("a final with no answer", lambda: _reply('{"decision_type": "final"}'), 2),
    ("cut off at the cap", lambda: _reply('{"decision_type": "FI', "length"), 1),
    ("refused by the provider", lambda: REJECTED, 3),
]


@pytest.fixture(params=JSON_OBJECT_MODELS, ids=lambda pair: pair[1])
def endless(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """(client, requests) for a server that gives ``reply`` to every request, forever."""

    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    provider, model = request.param

    def build(reply: Callable[[], httpx.Response]) -> tuple[BaseLLMClient, list[dict]]:
        bodies: list[dict] = []

        def server(sent: httpx.Request) -> httpx.Response:
            bodies.append(json.loads(sent.content))
            assert len(bodies) < 50, "looping"
            return reply()

        return hosted_client(provider, server, model=model), bodies

    return build


@pytest.mark.parametrize(
    ("reply", "requests"), [case[1:] for case in BAD_REPLIES], ids=[c[0] for c in BAD_REPLIES]
)
async def test_an_agent_stops_asking_for_a_valid_reply(endless, reply, requests: int) -> None:
    client, bodies = endless(reply)
    runtime = _Runtime(legal=client, contract=_llm())
    runtime.execution._retry_policy = ExecutionRetryPolicy()
    runtime.execution._retry_classifier = build_retry_classifier()

    handle = await runtime.execution.start(agent_id="legal", request=_request())
    result = await handle.reason()

    assert result.status is ExecutionStatusEnum.FAILED
    assert result.partial_response, "the user is told, never left with an empty answer"
    assert len(bodies) == requests
    assert all(body["response_format"] == {"type": "json_object"} for body in bodies)


@pytest.mark.parametrize(
    "reply", [case[1] for case in BAD_REPLIES], ids=[case[0] for case in BAD_REPLIES]
)
async def test_a_plan_is_asked_for_once_and_once_more_of_the_failover(
    endless, reply, mock_prompt_builder: Mock, mock_capability_catalog: Mock
) -> None:
    client, bodies = endless(reply)
    failover, failover_bodies = endless(reply)
    planner = LLMPlanGenerator(
        llm_client=client,
        fallback_llm_client=failover,
        prompt_builder=mock_prompt_builder,
        capability_catalog=mock_capability_catalog,
        timeout_seconds=30,
        min_fallback_seconds=0.1,
    )

    with pytest.raises(PlanningUnavailableError):
        await planner.generate(request=build_planning_request())

    # The provider's own refusal is sent again twice inside one call.
    each = 3 if reply() is REJECTED else 1
    assert (len(bodies), len(failover_bodies)) == (each, each)
