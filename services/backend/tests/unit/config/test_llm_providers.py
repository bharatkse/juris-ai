"""
LLM_PROVIDERS (config/llm_providers.py): the per-provider timeouts and the
rules that keep them consistent.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from config.llm_providers import (
    HOSTED_TURN_DEADLINE_CAP_S,
    LLMProviderInfo,
    default_llm_providers,
)
from config.model_catalog import ModelCapabilities, default_model_catalog


def _hosted(**timeouts: float) -> LLMProviderInfo:
    return LLMProviderInfo(
        label="Hosted", base_url="https://h", needs_key=True, models_url="https://h", **timeouts
    )


def test_an_agent_budget_longer_than_the_turn_is_refused() -> None:
    with pytest.raises(ValidationError, match="agent_budget_s .* must not exceed turn_deadline_s"):
        _hosted(agent_budget_s=120.0, turn_deadline_s=90.0)


def test_an_agent_budget_equal_to_the_turn_is_allowed() -> None:
    assert _hosted(agent_budget_s=90.0, turn_deadline_s=90.0).agent_budget_s == 90.0


def test_a_hosted_turn_is_capped_at_180_seconds() -> None:
    assert HOSTED_TURN_DEADLINE_CAP_S == 180.0
    assert _hosted(turn_deadline_s=180.0).turn_deadline_s == 180.0
    with pytest.raises(ValidationError, match="must not exceed 180"):
        _hosted(turn_deadline_s=181.0)


@pytest.mark.parametrize(
    ("name", "bounds"),
    [("groq", (90.0, 30.0, 50.0)), ("xai", (120.0, 30.0, 90.0))],
)
def test_the_hosted_defaults_leave_the_agent_the_turn_less_the_plan(
    name: str, bounds: tuple[float, float, float]
) -> None:
    info = default_llm_providers()[name]
    assert (info.turn_deadline_s, info.planner_timeout_s, info.agent_budget_s) == bounds
    assert info.agent_budget_s <= info.turn_deadline_s - info.planner_timeout_s


def test_local_keeps_its_cpu_sized_bounds() -> None:
    local = default_llm_providers()["local"]
    assert (local.turn_deadline_s, local.planner_timeout_s, local.agent_budget_s) == (
        300.0,
        120.0,
        300.0,
    )


# --- reasoning effort in the catalog ------------------------------------------


def test_every_hosted_model_that_takes_an_effort_defaults_to_low() -> None:
    for provider in ("groq", "xai"):
        for model, entry in default_model_catalog()[provider].items():
            if entry.supports_reasoning_effort:
                assert entry.default_reasoning_effort == "low", model
            else:
                assert entry.default_reasoning_effort is None, model


def test_no_non_reasoning_model_takes_an_effort() -> None:
    for models in default_model_catalog().values():
        for model, entry in models.items():
            if "non-reasoning" in model or not entry.reasoning:
                assert not entry.supports_reasoning_effort, model


def test_grok_4_3_does_not_take_high() -> None:
    entry = default_model_catalog()["xai"]["grok-4.3"]
    assert entry.accepts_reasoning_effort("medium")
    assert not entry.accepts_reasoning_effort("high")


@pytest.mark.parametrize(
    "fields",
    [
        {"default_reasoning_effort": "low"},  # without supports_reasoning_effort
        {
            "supports_reasoning_effort": True,
            "reasoning_efforts": ("low",),
            "default_reasoning_effort": "high",
        },
    ],
)
def test_a_default_effort_the_model_does_not_take_is_refused(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ModelCapabilities(supports_structured_output=True, **fields)


# -- Anthropic (JA-126) ---------------------------------------------------------


def test_anthropic_starts_at_groq_s_timeouts_with_its_key_server_side_only() -> None:
    anthropic = default_llm_providers()["anthropic"]
    assert anthropic.label == "Anthropic"
    assert anthropic.needs_key is True
    assert (anthropic.turn_deadline_s, anthropic.planner_timeout_s, anthropic.agent_budget_s) == (
        90.0,
        30.0,
        50.0,
    )
    # No UI key entry; only the catalog's models are taken from its list.
    assert anthropic.key_entry is False and anthropic.catalog_only is True
    assert all(
        info.key_entry and not info.catalog_only
        for name, info in default_llm_providers().items()
        if name != "anthropic"
    )


def test_the_claude_models_take_every_effort_and_default_to_low() -> None:
    claude = default_model_catalog()["anthropic"]
    assert set(claude) == {
        "claude-sonnet-5-6",
        "claude-haiku-5-5",
        "claude-opus-5-6",
        "claude-fable-5-2",
    }
    for entry in claude.values():
        assert entry.supports_structured_output and entry.supports_reasoning_effort
        assert entry.reasoning_efforts == ("low", "medium", "high", "xhigh", "max")
        assert entry.default_reasoning_effort == "low"
        assert entry.input_price_per_mtok and entry.output_price_per_mtok
    # Sonnet and Haiku on by default; Opus and Fable behind the cost flag.
    assert {model for model, entry in claude.items() if entry.cost_gated} == {
        "claude-opus-5-6",
        "claude-fable-5-2",
    }


def test_groq_and_xai_still_take_only_low_medium_high() -> None:
    catalog = default_model_catalog()
    for provider in ("groq", "xai"):
        for entry in catalog[provider].values():
            assert not entry.accepts_reasoning_effort("xhigh")
            assert not entry.accepts_reasoning_effort("max")
