"""
Every model the catalog offers has a token budget; xAI's come from its
model pages (context window) and stay under its 2x-price prompt tier.
"""

from __future__ import annotations

import pytest

from config.model_budget import default_model_budgets, models_without_budget
from config.model_catalog import default_model_catalog


def test_every_default_catalog_model_has_a_budget() -> None:
    assert models_without_budget(default_model_catalog(), default_model_budgets()) == []


# The Grok models these numbers were read for; a later one brings its own.
GROK_MODELS = (
    "grok-4.7",
    "grok-4.6",
    "grok-4.5",
    "grok-4.3",
    "grok-4.20-0309-reasoning",
    "grok-4.20-0309-non-reasoning",
)


def test_xai_budgets_use_the_documented_windows_and_stay_under_the_2x_tier() -> None:
    budgets = default_model_budgets()

    assert budgets["grok-4.7"].context_window == 500_000
    assert budgets["grok-4.3"].context_window == 1_000_000
    for model in GROK_MODELS:
        assert budgets[model].input_budget == 200_000


def test_a_catalog_model_without_a_budget_is_named_with_its_provider() -> None:
    catalog = {"xai": {"grok-4.7": object(), "grok-9": object()}, "local": {"qwen3:8b": object()}}

    assert models_without_budget(catalog, default_model_budgets()) == ["xai/grok-9"]


def test_xai_models_get_the_drafting_output_cap() -> None:
    budgets = default_model_budgets()
    for model in GROK_MODELS:
        assert budgets[model].max_output_tokens == 8192, model


def test_a_model_two_providers_list_gets_the_tighter_of_each_limit() -> None:
    from config.llm_providers import ModelTokenBudget
    from config.model_budget import _tighter

    wide = ModelTokenBudget(
        context_window=500_000, max_request_tokens=8_000, max_output_tokens=8_192
    )
    small = ModelTokenBudget(
        context_window=131_072, max_request_tokens=100_000, max_output_tokens=4_000
    )
    assert _tighter(wide, small) == ModelTokenBudget(
        context_window=131_072, max_request_tokens=8_000, max_output_tokens=4_000
    )


@pytest.mark.parametrize(
    "model", ["claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5-6", "claude-fable-5-2"]
)
def test_a_claude_model_s_cap_holds_thinking_and_a_drafted_document(model: str) -> None:
    budget = default_model_budgets()[model]
    assert budget.context_window == 1_000_000
    # Thinking shares max_tokens: room for it plus a ~3.2k-token draft.
    assert budget.max_output_tokens >= 8_192
    assert budget.input_budget == 100_000
