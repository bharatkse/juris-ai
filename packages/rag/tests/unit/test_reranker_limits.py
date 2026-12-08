"""
CrossEncoderReranker: output scale, relevance threshold, passage
truncation, score cache and the request deadline between batches; and
HybridRetriever's candidate cap and min score.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from juris_rag.errors import RerankError
from juris_rag.hybrid_retriever import HybridRetriever
from juris_rag.models import RetrievalResult
from juris_rag.reranker import CrossEncoderReranker

pytestmark = pytest.mark.asyncio


class Sigmoid:
    """Named like torch.nn.Sigmoid; only the class name is inspected."""


class _Model:
    """A cross-encoder that returns fixed probabilities by passage prefix."""

    def __init__(self, scores: dict[str, float], *, activation: object | None = None) -> None:
        self.scores = scores
        self.activation_fn = activation if activation is not None else Sigmoid()
        self.calls: list[list[tuple[str, str]]] = []
        self.on_call = None

    def predict(self, pairs, convert_to_numpy=True):
        self.calls.append(list(pairs))
        if self.on_call is not None:
            self.on_call()
        return [self.scores[text.split()[0]] for _, text in pairs]


def _result(chunk_id: str, text: str, score: float = 0.5) -> RetrievalResult:
    chunk = SimpleNamespace(id=chunk_id, text=text, metadata={}, source="s")
    return RetrievalResult(chunk=chunk, score=score, embeddings=[])


def _reranker(model: _Model, **kwargs) -> CrossEncoderReranker:
    reranker = CrossEncoderReranker(**kwargs)
    reranker._load = lambda: _install(reranker, model)  # type: ignore[method-assign]
    return reranker


def _install(reranker: CrossEncoderReranker, model: _Model) -> _Model:
    # Mirror _load()'s scale detection without loading a real model.
    reranker._output_is_probability = type(model.activation_fn).__name__ == "Sigmoid"
    return model


async def test_the_threshold_uses_the_models_probability_not_the_blend() -> None:
    """
    The default blend squashes a Sigmoid model's output again (0.01 ->
    0.50), which would pass any threshold below 0.5. min_relevance is
    compared with the model's own probability instead.
    """

    model = _Model({"a": 0.99, "b": 0.01})
    reranker = _reranker(model, retrieval_weight=0.0)

    results = await reranker.rerank(
        query="q",
        candidates=[_result("1", "a text"), _result("2", "b text")],
        top_k=2,
        min_relevance=0.3,
    )

    assert [r.chunk.id for r in results] == ["1"]
    # Ranking scores are the unchanged (tuned) blend.
    assert round(results[0].score, 2) == 0.73


async def test_the_blend_can_use_probabilities_directly() -> None:
    model = _Model({"a": 0.99, "b": 0.01})
    reranker = _reranker(model, retrieval_weight=0.0, raw_output_is_logit=False)

    results = await reranker.rerank(
        query="q",
        candidates=[_result("1", "a text"), _result("2", "b text")],
        top_k=2,
    )

    assert [round(r.score, 2) for r in results] == [0.99, 0.01]


async def test_chunks_below_min_relevance_are_not_returned() -> None:
    model = _Model({"a": 0.9, "b": 0.05, "c": 0.4})
    reranker = _reranker(model)

    results = await reranker.rerank(
        query="q",
        candidates=[_result("1", "a"), _result("2", "b"), _result("3", "c")],
        top_k=3,
        min_relevance=0.3,
    )

    assert [r.chunk.id for r in results] == ["1", "3"]


async def test_passages_are_truncated_and_scores_cached() -> None:
    model = _Model({"a": 0.9, "b": 0.2})
    reranker = _reranker(model, passage_chars=5)
    candidates = [_result("1", "a " + "x" * 500), _result("2", "b " + "y" * 500)]

    await reranker.rerank(query="q", candidates=candidates, top_k=2)
    await reranker.rerank(query="q", candidates=candidates, top_k=2)

    assert len(model.calls) == 1, "second rerank should be served from the cache"
    assert all(len(text) <= 5 for _, text in model.calls[0])


async def test_rerank_stops_between_batches_when_the_deadline_passes() -> None:
    model = _Model({"a": 0.9})
    deadline = time.monotonic() + 0.05
    reranker = _reranker(model, batch_size=2, remaining_seconds=lambda: deadline - time.monotonic())
    model.on_call = lambda: time.sleep(0.06)
    candidates = [_result(str(i), f"a {i}") for i in range(6)]

    with pytest.raises(RerankError):
        await reranker.rerank(query="q", candidates=candidates, top_k=3)

    assert len(model.calls) == 1, "only the batch already started may run"


class _Store:
    def __init__(self, results):
        self.results = results

    async def query(self, **_):
        return self.results


async def test_the_retriever_caps_candidates_and_passes_the_min_score() -> None:
    reranker = AsyncMock()
    reranker.rerank.return_value = []
    embedder = AsyncMock()
    embedder.embed_one.return_value = [0.1]
    embedder.metadata = SimpleNamespace(model_name="m")
    retriever = HybridRetriever(
        embedding_provider=embedder,
        vector_store=_Store([_result(str(i), f"v{i}") for i in range(20)]),
        keyword_store=_Store([_result(str(i), f"k{i}") for i in range(10, 30)]),
        reranker=reranker,
        rerank_candidates=8,
        min_rerank_score=0.3,
    )

    results = await retriever.retrieve(query="q", top_k=5)

    assert results == []
    kwargs = reranker.rerank.call_args.kwargs
    assert len(kwargs["candidates"]) == 8
    assert kwargs["min_relevance"] == 0.3


async def test_a_model_still_loading_is_not_waited_on_past_the_deadline() -> None:
    """
    A cold load (a download on an empty model cache) held a chat turn for
    4+ minutes on 2026-12-06. Past the deadline the search keeps the fused
    order instead (RerankError; HybridRetriever falls back).
    """

    model = _Model({"a": 0.9})
    deadline = time.monotonic() + 0.1
    reranker = CrossEncoderReranker(remaining_seconds=lambda: deadline - time.monotonic())

    def slow_load() -> _Model:
        time.sleep(0.5)
        return _install(reranker, model)

    reranker._load = slow_load  # type: ignore[method-assign]

    started = time.monotonic()
    with pytest.raises(RerankError, match="did not load before the deadline"):
        await reranker.rerank(query="q", candidates=[_result("1", "a 1")], top_k=1)

    assert time.monotonic() - started < 0.4
    assert model.calls == []


async def test_without_a_deadline_the_model_load_is_awaited() -> None:
    model = _Model({"a": 0.9})
    reranker = CrossEncoderReranker()

    def slow_load() -> _Model:
        time.sleep(0.05)
        return _install(reranker, model)

    reranker._load = slow_load  # type: ignore[method-assign]

    results = await reranker.rerank(query="q", candidates=[_result("1", "a 1")], top_k=1)

    assert [result.chunk.id for result in results] == ["1"]


async def test_warm_up_loads_the_model_and_scores_one_pair() -> None:
    model = _Model({"warm": 0.5})
    reranker = _reranker(model)

    reranker.warm_up()

    assert model.calls == [[("warm up", "warm up")]]
