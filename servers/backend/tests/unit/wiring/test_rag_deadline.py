"""
Unit tests: the reranker that wiring builds follows the chat turn's deadline.

rag_pipeline's CrossEncoderReranker takes the deadline as a port
(remaining_seconds); wiring/factories/rag.py's build_reranker passes
core.deadline.remaining_seconds, so core.deadline.deadline_within() stops
reranking between batches exactly as before the extraction.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from rag_pipeline.models import RetrievalResult

from core.deadline import deadline_within, remaining_seconds
from core.exceptions.rag import RerankError
from wiring.factories.rag import build_reranker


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


def test_build_reranker_passes_the_request_deadline() -> None:
    assert build_reranker(settings=_settings())._remaining_seconds is remaining_seconds


async def test_the_wired_reranker_stops_between_batches_when_the_deadline_passes() -> None:
    reranker = build_reranker(settings=_settings())
    reranker._batch_size = 2
    model = _Model()
    reranker._output_is_probability = False
    reranker._load = lambda: model  # type: ignore[method-assign]

    with deadline_within(0.05), pytest.raises(RerankError, match="deadline"):
        await reranker.rerank(query="q", candidates=[_result(str(i)) for i in range(6)], top_k=3)

    assert len(model.calls) == 1, "only the batch already started may run"
