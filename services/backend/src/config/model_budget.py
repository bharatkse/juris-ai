"""
Per-model token budgets.

The number that matters for a Groq on-demand request is the smaller of
the model's context window and the account's per-request TPM cap. A
131072-token window still fails when the account rejects anything over
8000 tokens (measured 2026-12-04: openai/gpt-oss-120b, Requested 8882,
Limit 8000). Other Groq models on this account use that same measured
cap until their own limit is observed; override with LLM_MODEL_BUDGETS.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from core.enums import GroqModelEnum, LLMMODELEnum

# Same window adapters/clients/llm/local.py requests as Ollama num_ctx.
_QWEN3_NUM_CTX = 32_768

# Measured on this Groq on-demand organization for openai/gpt-oss-120b.
_GROQ_ON_DEMAND_REQUEST_CAP = 8_000

# xAI context windows, from each model's page
# (docs.grok.com/developers/models/<id>, read 2026-12-14).
_XAI_CONTEXT_WINDOWS = {
    "grok-4.7": 500_000,
    "grok-4.6": 500_000,
    "grok-4.5": 500_000,
    "grok-4.3": 1_000_000,
    "grok-4.20-0309-reasoning": 1_000_000,
    "grok-4.20-0309-non-reasoning": 1_000_000,
}
# xAI bills a prompt of 200k tokens or more at twice the rate (same
# pages), so one request's prompt stays under that.
_XAI_REQUEST_CAP = 200_000
# The output an xAI agent decision may use (sent as max_completion_tokens).
# Drafting is the long case: a rent agreement was ~3.2k tokens (2026-12-16),
# and 2048 cut it off mid-JSON. The cap counts reasoning tokens too
# (completion_tokens 2048 at a 2048 cap, 190 of them reasoning).
_XAI_DRAFTING_OUTPUT_CAP = 8_192
# A model's documented maximum output, when its page states one; the cap
# is the lower of the two. None of the pages state one (read 2026-12-16),
# so every xAI model gets _XAI_DRAFTING_OUTPUT_CAP. Time bounds it too: at
# ~60 tokens/s, xAI's 90 s agent budget (LLM_PROVIDERS) ends a draft at
# ~5k tokens, before this cap.
_XAI_DOCUMENTED_MAX_OUTPUT: dict[str, int] = {}


def _xai_output_cap(model: str) -> int:
    return min(
        _XAI_DRAFTING_OUTPUT_CAP, _XAI_DOCUMENTED_MAX_OUTPUT.get(model, _XAI_DRAFTING_OUTPUT_CAP)
    )


# Anthropic (platform.claude.com/docs/en/about-claude/models/overview, read
# 2026-12-25): every catalog Claude model has a 1M context and 128K max
# output.
_CLAUDE_MODELS = ("claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5-6", "claude-fable-5-2")
_CLAUDE_CONTEXT_WINDOW = 1_000_000
# One request's prompt: far below the window. A turn's prompt is a few
# thousand tokens; this only bounds a runaway history or upload, and
# keeps Haiku 5.5 under its 100k-token price step.
_CLAUDE_REQUEST_CAP = 100_000
# max_tokens of a Claude agent decision. Thinking counts toward it, so it
# must hold the reasoning and the answer: a drafted rent agreement is
# ~3.2k tokens of JSON (2026-12-16), and at effort "low" the thinking is
# typically a few hundred to a couple of thousand tokens. 16384 leaves
# room for both; time (the 50 s agent budget) bounds a draft before this.
# Non-streamed calls stay well under the SDK-recommended ~16k ceiling.
_CLAUDE_OUTPUT_CAP = 16_384


class ModelTokenBudget(BaseModel):
    """What one model may be sent."""

    model_config = ConfigDict(frozen=True)

    context_window: int = Field(gt=0)
    max_request_tokens: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)

    @property
    def input_budget(self) -> int:
        """Tokens available for the prompt: the tighter of the two caps."""

        return min(self.context_window, self.max_request_tokens)


def default_model_budgets() -> dict[str, ModelTokenBudget]:
    """Code defaults. Env JSON overlays these; it does not replace the map."""

    # 2048 output: gpt-oss is a reasoning model and its reasoning tokens
    # count toward max_tokens, so 1024 can end a decision mid-JSON.
    groq = ModelTokenBudget(
        context_window=131_072,
        max_request_tokens=_GROQ_ON_DEMAND_REQUEST_CAP,
        max_output_tokens=2_048,
    )
    local = ModelTokenBudget(
        context_window=_QWEN3_NUM_CTX,
        max_request_tokens=_QWEN3_NUM_CTX,
        max_output_tokens=1_024,
    )
    xai = {
        model: ModelTokenBudget(
            context_window=window,
            max_request_tokens=min(window, _XAI_REQUEST_CAP),
            max_output_tokens=_xai_output_cap(model),
        )
        for model, window in _XAI_CONTEXT_WINDOWS.items()
    }
    claude = ModelTokenBudget(
        context_window=_CLAUDE_CONTEXT_WINDOW,
        max_request_tokens=_CLAUDE_REQUEST_CAP,
        max_output_tokens=_CLAUDE_OUTPUT_CAP,
    )
    return {
        **xai,
        **dict.fromkeys(_CLAUDE_MODELS, claude),
        GroqModelEnum.GPT_OSS_120B.value: groq,
        GroqModelEnum.GPT_OSS_20B.value: groq,
        GroqModelEnum.LLAMA_3_1_8B.value: groq,
        GroqModelEnum.LLAMA_3_3_70B.value: groq,
        LLMMODELEnum.QWEN3_4B.value: local,
        LLMMODELEnum.QWEN3_8B.value: local,
    }


def budget_for(model: str) -> ModelTokenBudget:
    """The default budget for ``model``, or a conservative unknown-model cap."""

    found = default_model_budgets().get(model)
    if found is not None:
        return found
    return ModelTokenBudget(
        context_window=8_192,
        max_request_tokens=_GROQ_ON_DEMAND_REQUEST_CAP,
        max_output_tokens=1_024,
    )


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

    ``raw`` is ``LLM_MODEL_BUDGETS``: ``{"openai/gpt-oss-120b":
    {"context_window": 131072, "max_request_tokens": 8000,
    "max_output_tokens": 1024}}``. Empty keeps the defaults.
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
