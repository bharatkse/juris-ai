"""
The input guardrail (review S6): built from INPUT_GUARD_* settings, and
its scorer asks Groq's prompt-attack classifier and parses the score it
returns as text.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.guardrails.input import InputGuardrailService
from core.enums import LLMProviderEnum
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
        "INPUT_GUARD_FAIL_MODE": "open",
        "INPUT_GUARD_CLASSIFIER_ACTION": "monitor",
    } | overrides
    for key, value in values.items():
        setattr(settings.guardrails, key, value)
    return settings


def _resolver(content: str) -> tuple[MagicMock, MagicMock]:
    client = MagicMock()
    client.generate = AsyncMock(return_value=SimpleNamespace(content=content))
    resolver = MagicMock()
    resolver.get = MagicMock(return_value=client)
    return resolver, client


def test_disabled_builds_nothing() -> None:
    assert (
        create_input_guardrail_service(
            settings=_settings(INPUT_GUARD_ENABLED=False), llm_resolver=MagicMock()
        )
        is None
    )


def test_no_model_means_heuristics_only() -> None:
    guard = create_input_guardrail_service(settings=_settings(), llm_resolver=MagicMock())

    assert isinstance(guard, InputGuardrailService)
    assert guard._scorer is None


def test_a_model_adds_the_classifier_with_the_configured_limits() -> None:
    guard = create_input_guardrail_service(
        settings=_settings(
            INPUT_GUARD_MODEL=f" {MODEL} ",
            INPUT_GUARD_THRESHOLD=0.7,
            INPUT_GUARD_TIMEOUT_S=2.0,
            INPUT_GUARD_FAIL_MODE="closed",
            INPUT_GUARD_CLASSIFIER_ACTION="reject",
        ),
        llm_resolver=MagicMock(),
    )

    assert guard is not None
    assert guard._scorer is not None
    assert (
        guard._threshold,
        guard._timeout_seconds,
        guard._fail_mode,
        guard._classifier_action,
    ) == (0.7, 2.0, "closed", "reject")


def test_the_defaults_are_the_classifier_at_0_5_in_monitor_mode_failing_open() -> None:
    from config.guardrails import GuardrailSettings

    # The code defaults, not whatever the environment sets.
    fields = GuardrailSettings.model_fields

    assert fields["INPUT_GUARD_ENABLED"].default is True
    assert fields["INPUT_GUARD_MODEL"].default == MODEL
    assert fields["INPUT_GUARD_THRESHOLD"].default == 0.5
    assert fields["INPUT_GUARD_CLASSIFIER_ACTION"].default == "monitor"
    assert fields["INPUT_GUARD_FAIL_MODE"].default == "open"


async def test_the_scorer_asks_groq_with_the_model_and_parses_the_score() -> None:
    resolver, client = _resolver("0.9995829463005066\n")

    score = await build_prompt_attack_scorer(model=MODEL, llm_resolver=resolver)("hi")

    assert score == pytest.approx(0.99958, abs=1e-5)
    resolver.get.assert_called_once_with(LLMProviderEnum.GROQ)
    request = client.generate.await_args.kwargs["request"]
    assert request.inference.model == MODEL
    assert request.inference.temperature == 0.0
    assert [message.content for message in request.messages] == ["hi"]


@pytest.mark.parametrize("content", ["safe", "", "1.5", "-0.1"])
async def test_an_unusable_score_is_an_error(content: str) -> None:
    resolver, _client = _resolver(content)

    with pytest.raises(ValueError):
        await build_prompt_attack_scorer(model=MODEL, llm_resolver=resolver)("hi")
