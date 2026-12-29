"""
Unit tests: the reranker that wiring builds follows the chat turn's deadline.

juris_rag's CrossEncoderReranker takes the deadline as a port
(remaining_seconds); wiring/factories/rag.py's build_reranker passes what
is left of core.deadline's deadline less turn.answer_reserve_s, so
core.deadline.deadline_within() stops reranking between batches, and
stops waiting for a model still loading, while the answer still fits.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from juris_rag import RetrievalResult
from juris_rag.errors import RerankError

from core.deadline import deadline_within
from core.runtime_config import RuntimeConfig, runtime_config_scope
from wiring.factories.rag import build_reranker

NO_RESERVE = RuntimeConfig(turn_answer_reserve_s=0.0)


class _Model:
    def __init__(self) -> None:
        self.activation_fn = SimpleNamespace()
        self.calls: list[list[tuple[str, str]]] = []

    def predict(self, pairs, convert_to_numpy=True):
        self.calls.append(list(pairs))
        time.sleep(0.06)
        return [0.9 for _ in pairs]


def _settings() -> SimpleNamespace:
    return SimpleNamespace(llm=SimpleNamespace(rag_rerank_passage_chars=None))


def _result(chunk_id: str) -> RetrievalResult:
    chunk = SimpleNamespace(id=chunk_id, text=f"a {chunk_id}", metadata={}, source="s")
    return RetrievalResult(chunk=chunk, score=0.5, embeddings=[])  # type: ignore[arg-type]


def test_the_reranker_deadline_is_the_turn_deadline_less_the_answer_reserve() -> None:
    port = build_reranker(settings=_settings())._remaining_seconds

    assert port() is None  # outside a turn (the retrieval evaluation): no limit
    with runtime_config_scope(RuntimeConfig(turn_answer_reserve_s=15.0)), deadline_within(60):
        left = port()

    assert left is not None and 44.0 < left <= 45.0


async def test_reranking_stops_when_only_the_answer_reserve_is_left() -> None:
    """
    2026-12-07: a search waited for a model still loading until the turn
    deadline itself, and the answer had no time left.
    """

    reranker = build_reranker(settings=_settings())
    model = _Model()
    reranker._output_is_probability = False
    reranker._load = lambda: model  # type: ignore[method-assign]

    with (
        runtime_config_scope(RuntimeConfig(turn_answer_reserve_s=15.0)),
        deadline_within(10),
        pytest.raises(RerankError, match="deadline"),
    ):
        await reranker.rerank(query="q", candidates=[_result("1")], top_k=1)

    assert model.calls == []


async def test_the_wired_reranker_stops_between_batches_when_the_deadline_passes() -> None:
    reranker = build_reranker(settings=_settings())
    reranker._batch_size = 2
    model = _Model()
    reranker._output_is_probability = False
    reranker._load = lambda: model  # type: ignore[method-assign]

    with (
        runtime_config_scope(NO_RESERVE),
        deadline_within(0.05),
        pytest.raises(RerankError, match="deadline"),
    ):
        await reranker.rerank(query="q", candidates=[_result(str(i)) for i in range(6)], top_k=3)

    assert len(model.calls) == 1, "only the batch already started may run"
