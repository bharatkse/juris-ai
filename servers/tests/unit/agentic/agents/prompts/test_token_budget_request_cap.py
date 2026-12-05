"""
fit_to_budget against a per-request token cap smaller than the window
(Groq on-demand: 8000 tokens for a 131072-token model).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest

from agentic.agents.prompts.token_budget import (
    estimate_tokens,
    fit_to_budget,
    install_model_budgets,
    limits_for,
    request_cap_override,
)
from config.model_budget import ModelTokenBudget, budget_for, merge_budget_overrides
from core.dto.message import MessageDTO
from core.dto.tool import RetrievedContentDTO
from core.enums import MessageRoleEnum, RetrievalSourceEnum

MODEL = "openai/gpt-oss-120b"


@pytest.fixture(autouse=True)
def _small_cap() -> Iterator[None]:
    install_model_budgets(
        {
            MODEL: ModelTokenBudget(
                context_window=131_072,
                max_request_tokens=2_000,
                max_output_tokens=256,
            )
        }
    )
    yield
    install_model_budgets({})


def _message(role: MessageRoleEnum, text: str) -> MessageDTO:
    return MessageDTO(role=role, content=text)


def _evidence(chunk_id: str, words: int, score: float) -> RetrievedContentDTO:
    return RetrievedContentDTO(
        source=RetrievalSourceEnum.DOCUMENT,
        source_name="it_act_2000.pdf",
        content=("Section text " * words).strip(),
        score=score,
        metadata={"chunk_id": chunk_id},
    )


def test_the_defaults_reflect_the_groq_on_demand_cap() -> None:
    groq = budget_for(MODEL)

    assert groq.context_window == 131_072
    assert groq.max_request_tokens == 8_000
    assert groq.input_budget == 8_000


def test_env_json_overlays_one_model_and_keeps_the_rest() -> None:
    budgets = merge_budget_overrides(
        '{"openai/gpt-oss-120b": {"context_window": 131072, '
        '"max_request_tokens": 30000, "max_output_tokens": 4096}}'
    )

    assert budgets[MODEL].max_request_tokens == 30_000
    assert budgets["openai/gpt-oss-20b"].max_request_tokens == 8_000


def test_the_request_cap_not_the_window_bounds_the_prompt() -> None:
    history = [
        _message(MessageRoleEnum.USER if i % 2 == 0 else MessageRoleEnum.ASSISTANT, "word " * 400)
        for i in range(10)
    ]
    history.append(_message(MessageRoleEnum.USER, "what is article 21 in india?"))

    kept, _, report = fit_to_budget(
        system_prompt="You are a legal assistant.",
        history=history,
        context=(),
        model=MODEL,
        reserved_output_tokens=256,
    )

    assert report.request_cap == 2_000
    assert report.used_tokens <= report.available_tokens
    assert report.history_messages_dropped > 0
    # Oldest first: what survives is the most recent tail.
    assert kept == history[-len(kept) :]


def test_the_latest_user_message_is_never_dropped() -> None:
    latest = _message(MessageRoleEnum.USER, "what is article 21 in india? " + "detail " * 900)
    history = [_message(MessageRoleEnum.ASSISTANT, "earlier " * 300), latest]

    kept, _, _ = fit_to_budget(
        system_prompt="System.",
        history=history,
        context=(),
        model=MODEL,
        reserved_output_tokens=256,
    )

    assert latest in kept


def test_evidence_is_compressed_with_its_id_before_it_is_dropped() -> None:
    context = [_evidence(f"kchn_{i}", 300, score=0.9 - i * 0.1) for i in range(3)]

    _, kept_context, report = fit_to_budget(
        system_prompt="System.",
        history=[_message(MessageRoleEnum.USER, "question")],
        context=context,
        model=MODEL,
        reserved_output_tokens=256,
    )

    assert kept_context, "compressed evidence should fit"
    for item in kept_context:
        assert item.content.startswith("id=kchn_")
        assert item.metadata["chunk_id"].startswith("kchn_")
        assert estimate_tokens(item.content) < 120
    assert report.used_tokens <= report.available_tokens


def test_a_tighter_override_shrinks_the_budget_for_one_retry() -> None:
    history = [_message(MessageRoleEnum.USER, "word " * 600) for _ in range(4)]

    _, _, normal = fit_to_budget(
        system_prompt="System.",
        history=history,
        context=(),
        model=MODEL,
        reserved_output_tokens=256,
    )
    token = request_cap_override.set(1_200)
    try:
        _, _, tighter = fit_to_budget(
            system_prompt="System.",
            history=history,
            context=(),
            model=MODEL,
            reserved_output_tokens=256,
        )
    finally:
        request_cap_override.reset(token)

    assert tighter.request_cap == 1_200
    assert tighter.used_tokens < normal.used_tokens


def test_segments_are_logged_at_debug(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="agentic.agents.prompts.token_budget")

    fit_to_budget(
        system_prompt="System prompt.",
        history=[_message(MessageRoleEnum.USER, "question")],
        context=[_evidence("kchn_1", 50, 0.9)],
        model=MODEL,
        reserved_output_tokens=256,
        segments={"system": "System prompt.", "tools": "retriever(query)"},
    )

    records = [
        r for r in caplog.records if getattr(r, "operation", None) == "prompt_token_segments"
    ]
    assert records
    segments = records[-1].segments
    assert set(segments) >= {"system", "tools", "history", "evidence"}
    assert segments["evidence"] > segments["tools"]


def test_installed_budgets_win_over_defaults() -> None:
    assert limits_for(MODEL).max_request_tokens == 2_000
