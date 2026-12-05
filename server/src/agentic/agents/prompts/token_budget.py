"""
Token budgeting and truncation for agent prompts.

Token counting
--------------
There is no single, ungated, offline tokenizer that exactly matches
every model this app can route to: Groq serves Llama-3.x and
OpenAI-gpt-oss models, the local provider serves Qwen3 -- three
different vocabularies, none of them cl100k_base (GPT-4's tokenizer).
Llama's own tokenizer files are gated behind a Hugging Face license
acceptance; bundling and matching a separate exact tokenizer per model
family is real work for a token *budget* (a safety margin, not an
exact bill) that doesn't need to be worth it here.

cl100k_base (via tiktoken, already resolvable in this environment) is
used as the approximation: it's a real BPE tokenizer, not a chars/4
heuristic, and is the standard fallback used across the industry when
an exact match isn't available. It's known to generally undercount
relative to Llama-family tokenizers on English text (Llama's BPE merges
are less aggressive) -- SAFETY_MARGIN_RATIO below compensates for that
by inflating every count rather than budgeting to the exact edge. This
has NOT been empirically measured against this app's actual traffic;
treat it as a documented approximation, not a guarantee.

Context windows
----------------
Sourced from provider documentation, not measured here (see
MODEL_CONTEXT_WINDOWS). Qwen3's local entries deliberately do NOT use
Qwen3's native 32K window -- see the comment there for why.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import lru_cache

import tiktoken

from adapters.clients.llm.local import QWEN3_NUM_CTX
from adapters.observability.logger import get_logger
from config.model_budget import ModelTokenBudget, budget_for
from core.dto.message import MessageDTO
from core.dto.tool import RetrievedContentDTO
from core.enums import GroqModelEnum, LLMMODELEnum, MessageRoleEnum

logger = get_logger(__name__)

_ENCODING_NAME = "cl100k_base"

# See module docstring: cl100k_base tends to undercount Llama-family
# tokens on English text. Treat every counted token as this much more.
SAFETY_MARGIN_RATIO = 0.20

# Context windows sourced from provider documentation (Groq's model
# card pages, as of this writing), not measured against this app's
# actual traffic.
#
# The Qwen3 (local/Ollama) entries use QWEN3_NUM_CTX -- the same
# constant adapters/clients/llm/local.py now explicitly passes as
# Ollama's num_ctx request option, so this registry can never silently
# drift from what's actually requested. Previously this used Ollama's
# own bare default (2048) because local.py never set num_ctx at all;
# now that it does (Qwen3's real native window), the budget matches
# what's actually served.
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    GroqModelEnum.LLAMA_3_1_8B: 131_072,
    GroqModelEnum.LLAMA_3_3_70B: 131_072,
    GroqModelEnum.GPT_OSS_120B: 131_072,
    GroqModelEnum.GPT_OSS_20B: 131_072,
    LLMMODELEnum.QWEN3_4B: QWEN3_NUM_CTX,
    LLMMODELEnum.QWEN3_8B: QWEN3_NUM_CTX,
}

# Conservative fallback for a model string this registry doesn't
# recognize (e.g. a newly configured model not yet added above).
DEFAULT_CONTEXT_WINDOW = 8_192

# Used when the caller doesn't know the task's resolved
# max_output_tokens yet at prompt-build time (see BaseAgent._reason,
# which builds the prompt before resolving the full InferencePolicy).
DEFAULT_RESERVED_OUTPUT_TOKENS = 2_048

# Fixed headroom below the theoretical available budget, independent
# of SAFETY_MARGIN_RATIO's per-token inflation -- covers per-message
# formatting overhead (role markers, separators) that raw content
# token-counting doesn't capture.
FIXED_SAFETY_MARGIN_TOKENS = 256

# Set for the single tighter retry after a provider 413. None: the
# model's configured cap.
request_cap_override: ContextVar[int | None] = ContextVar(
    "llm_request_cap_override",
    default=None,
)

_installed_budgets: dict[str, ModelTokenBudget] = {}


def install_model_budgets(budgets: Mapping[str, ModelTokenBudget]) -> None:
    """Process-lifetime overlay from settings (wiring). Empty clears it."""

    _installed_budgets.clear()
    _installed_budgets.update(budgets)


def limits_for(model: str) -> ModelTokenBudget:
    """Installed budget for ``model``, else the config default."""

    installed = _installed_budgets.get(model)
    if installed is not None:
        return installed
    return budget_for(model)


@lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding(_ENCODING_NAME)


def count_tokens(text: str) -> int:
    """Raw cl100k_base token count for ``text`` (0 for empty/blank)."""

    if not text:
        return 0

    return len(_encoding().encode(text))


def estimate_tokens(text: str) -> int:
    """count_tokens() inflated by SAFETY_MARGIN_RATIO -- use this for
    budgeting decisions, not count_tokens() directly."""

    return math.ceil(count_tokens(text) * (1 + SAFETY_MARGIN_RATIO))


def context_window_for(model: str) -> int:
    """Return the configured context window for ``model``, or
    DEFAULT_CONTEXT_WINDOW if the model isn't in the registry."""

    window = MODEL_CONTEXT_WINDOWS.get(model)

    if window is None:
        logger.warning(
            "No configured context window for model '%s'; using the "
            "conservative default of %d tokens.",
            model,
            DEFAULT_CONTEXT_WINDOW,
        )
        return DEFAULT_CONTEXT_WINDOW

    return window


@dataclass(frozen=True, slots=True)
class TruncationReport:
    """What fit_to_budget() actually had to drop, if anything."""

    history_messages_dropped: int
    context_items_dropped: int
    available_tokens: int
    used_tokens: int
    segments: tuple[tuple[str, int], ...] = ()
    request_cap: int = 0
    context_window: int = 0

    @property
    def truncated(self) -> bool:
        return self.history_messages_dropped > 0 or self.context_items_dropped > 0


def _is_user_message(message: MessageDTO) -> bool:
    role = message.role
    return (
        role is MessageRoleEnum.USER or getattr(role, "value", None) == MessageRoleEnum.USER.value
    )


def _compress_evidence(item: RetrievedContentDTO) -> RetrievedContentDTO:
    """Keep the identity of a chunk and a short excerpt of its text."""

    ident = (
        item.metadata.get("chunk_id")
        or item.metadata.get("knowledge_source_id")
        or item.source_name
    )
    excerpt = item.content[:180]
    compressed: RetrievedContentDTO = replace(
        item,
        content=f"id={ident} source={item.source_name} excerpt={excerpt}",
    )
    return compressed


def fit_to_budget(
    *,
    system_prompt: str,
    history: Sequence[MessageDTO],
    context: Sequence[RetrievedContentDTO],
    model: str,
    reserved_output_tokens: int = DEFAULT_RESERVED_OUTPUT_TOKENS,
    segments: Mapping[str, str] | None = None,
) -> tuple[list[MessageDTO], list[RetrievedContentDTO], TruncationReport]:
    """
    Trim ``history`` and ``context`` to fit the tighter of the model's
    context window and its per-request token cap, never touching
    ``system_prompt`` or the latest user message.

    Drop order when over budget: oldest history first (except that
    latest user message), then compress retrieved evidence down to an
    id and a short excerpt, then drop the lowest-scored compressed
    evidence. ``segments`` is diagnostic only: named pieces of the
    request (system, tools, history, evidence) logged before trimming.
    """

    limits = limits_for(model)
    override = request_cap_override.get()
    request_cap = limits.max_request_tokens
    if override is not None:
        request_cap = min(request_cap, override)
    window = min(limits.context_window, request_cap)
    # Everything the provider counts besides the prompt messages: the
    # requested completion and, for structured calls, the response
    # schema. BaseAgent passes both; other callers pass the output only.
    output_reserve = reserved_output_tokens
    system_tokens = estimate_tokens(system_prompt)
    available = window - output_reserve - system_tokens - FIXED_SAFETY_MARGIN_TOKENS

    named = dict(segments or {})
    if "system" not in named:
        named["system"] = system_prompt
    segment_tokens = tuple((name, estimate_tokens(text)) for name, text in named.items() if text)
    history_tokens = sum(estimate_tokens(message.content) for message in history)
    evidence_tokens = sum(estimate_tokens(item.content) for item in context)
    breakdown = segment_tokens + (
        ("history", history_tokens),
        ("evidence", evidence_tokens),
    )
    logger.debug(
        "Prompt token segments.",
        extra={
            "operation": "prompt_token_segments",
            "model": model,
            "request_cap": request_cap,
            "context_window": limits.context_window,
            "budget_tokens": window,
            "reserved_output_tokens": output_reserve,
            "segments": dict(breakdown),
        },
    )

    protected = next((message for message in reversed(history) if _is_user_message(message)), None)

    if available <= 0:
        logger.critical(
            "System prompt (+reserved output) alone exceeds the request "
            "budget: model=%s budget=%d system_tokens=%d "
            "reserved_output_tokens=%d request_cap=%d.",
            model,
            window,
            system_tokens,
            output_reserve,
            request_cap,
        )
        kept_user = [protected] if protected is not None else []
        return (
            kept_user,
            [],
            TruncationReport(
                history_messages_dropped=len(history) - len(kept_user),
                context_items_dropped=len(context),
                available_tokens=max(available, 0),
                used_tokens=sum(estimate_tokens(message.content) for message in kept_user),
                segments=breakdown,
                request_cap=request_cap,
                context_window=limits.context_window,
            ),
        )

    kept_history = list(history)
    kept_context = sorted(
        context,
        key=lambda item: (item.score if item.score is not None else float("-inf")),
    )

    def _current_tokens() -> int:
        return sum(estimate_tokens(m.content) for m in kept_history) + sum(
            estimate_tokens(c.content) for c in kept_context
        )

    history_dropped = 0
    context_dropped = 0

    while _current_tokens() > available:
        drop_at = next(
            (index for index, message in enumerate(kept_history) if message is not protected),
            None,
        )
        if drop_at is None:
            break
        kept_history.pop(drop_at)
        history_dropped += 1

    if _current_tokens() > available and kept_context:
        kept_context = [_compress_evidence(item) for item in kept_context]

    while _current_tokens() > available and kept_context:
        kept_context.pop(0)
        context_dropped += 1

    if context_dropped:
        surviving = {id(item) for item in kept_context}
        # Compression replaced the objects, so identity no longer
        # matches the originals. Keep the compressed survivors in
        # their current (lowest-score-first) order; the dropped ones
        # are already gone.
        kept_context = [item for item in kept_context if id(item) in surviving]

    report = TruncationReport(
        history_messages_dropped=history_dropped,
        context_items_dropped=context_dropped,
        available_tokens=available,
        used_tokens=_current_tokens(),
        segments=breakdown,
        request_cap=request_cap,
        context_window=limits.context_window,
    )

    if report.truncated or report.used_tokens + system_tokens > request_cap:
        logger.info(
            "Prompt fitted to the request cap.",
            extra={
                "operation": "prompt_token_budget",
                "model": model,
                "request_cap": request_cap,
                "budget_tokens": window,
                "available_tokens": available,
                "used_tokens": report.used_tokens,
                "system_tokens": system_tokens,
                "history_dropped": history_dropped,
                "context_dropped": context_dropped,
                "segments": dict(breakdown),
            },
        )

    return kept_history, kept_context, report
