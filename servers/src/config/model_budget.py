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

from pydantic import BaseModel, ConfigDict, Field

from core.enums import GroqModelEnum, LLMMODELEnum

# Same window adapters/clients/llm/local.py requests as Ollama num_ctx.
_QWEN3_NUM_CTX = 32_768

# Measured on this Groq on-demand organization for openai/gpt-oss-120b.
_GROQ_ON_DEMAND_REQUEST_CAP = 8_000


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
    return {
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
