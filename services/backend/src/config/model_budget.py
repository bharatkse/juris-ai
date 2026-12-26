"""
Per-model token budgets, from llm_providers.yaml.

The number that matters for a request is the smaller of the model's context
window and the account's per-request cap: a 131072-token window still fails
when the account rejects anything over 8000 tokens. Override with
LLM_MODEL_BUDGETS.

Budgets are looked up by model id alone. When two providers list the same
id, the tighter of each limit applies to both.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from config.llm_providers import ModelTokenBudget, llm_spec

# A model with no entry: small enough for any provider's request cap.
_UNKNOWN_MODEL = ModelTokenBudget(
    context_window=8_192, max_request_tokens=8_000, max_output_tokens=1_024
)


def _tighter(a: ModelTokenBudget, b: ModelTokenBudget) -> ModelTokenBudget:
    return ModelTokenBudget(
        context_window=min(a.context_window, b.context_window),
        max_request_tokens=min(a.max_request_tokens, b.max_request_tokens),
        max_output_tokens=min(a.max_output_tokens, b.max_output_tokens),
    )


def default_model_budgets() -> dict[str, ModelTokenBudget]:
    """The spec's budgets. Env JSON overlays these; it does not replace the map."""

    budgets: dict[str, ModelTokenBudget] = {}
    for entry in llm_spec().providers:
        for model in entry.models:
            budget = model.budget()
            known = budgets.get(model.id)
            budgets[model.id] = budget if known is None else _tighter(known, budget)
    return budgets


def budget_for(model: str) -> ModelTokenBudget:
    """The default budget for ``model``, or a conservative unknown-model cap."""

    found = default_model_budgets().get(model)
    if found is not None:
        return found
    return _UNKNOWN_MODEL


def models_without_budget(
    catalog: Mapping[str, Mapping[str, object]], budgets: Mapping[str, ModelTokenBudget]
) -> list[str]:
    """Catalog models with no budget entry: they get budget_for()'s small fallback."""

    return sorted(
        f"{provider}/{model}"
        for provider, models in catalog.items()
        for model in models
        if model not in budgets
    )


def merge_budget_overrides(raw: str) -> dict[str, ModelTokenBudget]:
    """
    Defaults overlaid with a JSON object.

    ``raw`` is ``LLM_MODEL_BUDGETS``: ``{"<model id>": {"context_window":
    131072, "max_request_tokens": 8000, "max_output_tokens": 1024}}``. Empty
    keeps the defaults.
    """

    budgets = default_model_budgets()
    text = raw.strip()
    if not text:
        return budgets
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("LLM_MODEL_BUDGETS must be a JSON object.")
    for model, payload in parsed.items():
        budgets[str(model)] = ModelTokenBudget.model_validate(payload)
    return budgets
