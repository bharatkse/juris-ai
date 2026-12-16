"""
The input guardrail (review S6): built from INPUT_GUARD_* settings. Its
scorer asks Groq's Prompt Guard when Groq has a usable key, and the local
model's classifier when it hasn't or Groq can't answer.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.guardrails.input import InputGuardrailService
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientServiceUnavailableError
from core.exceptions.credentials import LLMCredentialMissingError
from wiring.factories.guardrails import (
    build_prompt_attack_scorer,
    create_input_guardrail_service,
)

MODEL = "meta-llama/llama-prompt-guard-2-86m"


def _settings(**overrides: object) -> MagicMock:
    settings = MagicMock()
    values = {
        "INPUT_GUARD_ENABLED": True,
        "INPUT_GUARD_MODEL": "",
        "INPUT_GUARD_THRESHOLD": 0.5,
        "INPUT_GUARD_TIMEOUT_S": 1.5,
        "INPUT_GUARD_LOCAL_TIMEOUT_S": 60.0,
        "INPUT_GUARD_CLASSIFIER_ACTION": "monitor",
    } | overrides
    for key, value in values.items():
        setattr(settings.guardrails, key, value)
    return settings


def _resolver(
    *,
    groq: str | Exception = "0.9995829463005066\n",
    local: str = "attack",
    route: LLMProviderEnum = LLMProviderEnum.GROQ,
) -> tuple[MagicMock, MagicMock, MagicMock]:
    groq_client = MagicMock()
    groq_client.generate = (
        AsyncMock(side_effect=groq)
        if isinstance(groq, Exception)
        else AsyncMock(return_value=SimpleNamespace(content=groq))
    )
    local_client = MagicMock()
    local_client.generate_structured = AsyncMock(return_value=SimpleNamespace(verdict=local))
    clients = {LLMProviderEnum.GROQ: groq_client, LLMProviderEnum.LOCAL: local_client}
    resolver = MagicMock()
    resolver.get = MagicMock(side_effect=clients.__getitem__)
    resolver.internal.return_value.route = AsyncMock(
        return_value=SimpleNamespace(provider=route.value)
    )
    return resolver, groq_client, local_client


def _scorer(resolver: MagicMock, *, model: str = MODEL, groq_timeout_s: float = 1.5):
    return build_prompt_attack_scorer(
        model=model,
        llm_resolver=resolver,
        groq_timeout_s=groq_timeout_s,
        local_timeout_s=60.0,
    )


def test_disabled_builds_nothing() -> None:
    assert (
        create_input_guardrail_service(
            settings=_settings(INPUT_GUARD_ENABLED=False), llm_resolver=MagicMock()
        )
        is None
    )


def test_the_classifier_is_built_even_without_a_groq_model() -> None:
    guard = create_input_guardrail_service(settings=_settings(), llm_resolver=MagicMock())

    assert isinstance(guard, InputGuardrailService)
    assert guard._scorer is not None


def test_the_configured_limits_reach_the_guard() -> None:
    guard = create_input_guardrail_service(
        settings=_settings(
            INPUT_GUARD_MODEL=f" {MODEL} ",
            INPUT_GUARD_THRESHOLD=0.7,
            INPUT_GUARD_TIMEOUT_S=2.0,
            INPUT_GUARD_LOCAL_TIMEOUT_S=30.0,
            INPUT_GUARD_CLASSIFIER_ACTION="reject",
        ),
        llm_resolver=MagicMock(),
    )

    assert guard is not None
    # The guard's own bound covers Groq's attempt and then the local one.
    assert (
        guard._threshold,
        guard._timeout_seconds,
        guard._classifier_action,
    ) == (0.7, 32.0, "reject")


def test_the_defaults_are_the_classifier_at_0_5_in_monitor_mode_failing_closed() -> None:
    from config.guardrails import GuardrailSettings

    # The code defaults, not whatever the environment sets.
    fields = GuardrailSettings.model_fields

    assert fields["INPUT_GUARD_ENABLED"].default is True
    assert fields["INPUT_GUARD_MODEL"].default == MODEL
    assert fields["INPUT_GUARD_THRESHOLD"].default == 0.5
    assert fields["INPUT_GUARD_CLASSIFIER_ACTION"].default == "monitor"
    assert "INPUT_GUARD_FAIL_MODE" not in fields
    assert fields["INPUT_GUARD_LOCAL_TIMEOUT_S"].default == 60.0


async def test_the_scorer_asks_groq_with_the_model_and_parses_the_score() -> None:
    resolver, groq, local = _resolver()

    score = await _scorer(resolver)("hi")

    assert score == pytest.approx(0.99958, abs=1e-5)
    request = groq.generate.await_args.kwargs["request"]
    assert request.inference.model == MODEL
    assert request.inference.temperature == 0.0
    assert [message.content for message in request.messages] == ["hi"]
    local.generate_structured.assert_not_awaited()


@pytest.mark.parametrize(
    "groq",
    [
        "safe",
        "",
        "1.5",
        "-0.1",
        ClientServiceUnavailableError("503"),
        LLMCredentialMissingError(provider="groq"),
    ],
)
async def test_groq_failing_hands_the_text_to_the_local_model(groq: str | Exception) -> None:
    resolver, _groq, local = _resolver(groq=groq)

    score = await _scorer(resolver)("hi")

    assert score == 1.0
    local.generate_structured.assert_awaited_once()


async def test_groq_running_out_of_time_hands_the_text_to_the_local_model() -> None:
    resolver, groq, local = _resolver()

    async def slow(**_: object) -> None:
        await asyncio.sleep(1)

    groq.generate = AsyncMock(side_effect=slow)

    assert await _scorer(resolver, groq_timeout_s=0.01)("hi") == 1.0
    local.generate_structured.assert_awaited_once()


@pytest.mark.parametrize(
    ("route", "model"),
    [(LLMProviderEnum.LOCAL, MODEL), (LLMProviderEnum.GROQ, "")],
    ids=["no_usable_groq_key", "no_groq_model"],
)
async def test_the_local_model_answers_without_groq(route: LLMProviderEnum, model: str) -> None:
    resolver, groq, local = _resolver(route=route, local="benign")

    assert await _scorer(resolver, model=model)("hi") == 0.0
    groq.generate.assert_not_awaited()


async def test_the_local_model_failing_too_reaches_the_guard() -> None:
    resolver, _groq, local = _resolver(groq=ClientServiceUnavailableError("503"))
    local.generate_structured = AsyncMock(side_effect=ClientServiceUnavailableError("down"))

    with pytest.raises(ClientServiceUnavailableError):
        await _scorer(resolver)("hi")
