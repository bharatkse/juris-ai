"""
Cross-encoder reranker.

Vector and keyword retrieval provide fast, coarse candidate sets.
The cross-encoder performs second-stage reranking by evaluating the
query and each candidate chunk jointly.

Pipeline:

    VectorStore.query()
          \
           → HybridRetriever → RRF → CrossEncoderReranker
          /
    KeywordStore.query()

The reranker changes only the relevance score of RetrievalResult.

It does NOT:

    - generate embeddings
    - perform vector retrieval
    - perform keyword retrieval
    - perform RRF fusion
    - remove embedding representations
    - manage persistence
    - call an LLM
    - execute agents
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import threading
from collections import OrderedDict
from typing import Any

from juris_rag._model_cache import load_cached_first
from juris_rag.errors import RerankError
from juris_rag.models import RetrievalResult
from juris_rag.ports import RemainingSeconds, no_deadline
from juris_rag.protocols.reranker import RerankerProtocol

logger = logging.getLogger(__name__)


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    z = math.exp(value)
    return z / (1.0 + z)


DEFAULT_RERANKER_MODEL = "BAAI/bge-reranker-base"
DEFAULT_RETRIEVAL_WEIGHT = 0.20
# Pairs per predict() call. The deadline is checked between batches, so
# this bounds how far a rerank can run past it: 8 pairs of 400 chars took
# ~1.2 s on the dev CPU host (2026-12-04).
DEFAULT_BATCH_SIZE = 8
DEFAULT_CACHE_SIZE = 4096


class CrossEncoderReranker(RerankerProtocol):
    """
    Cross-encoder implementation of the RAG reranking capability.

    The reranker operates on RetrievalResult objects so the complete
    retrieval representation is preserved throughout reranking.

    The final ranking combines:

        80% cross-encoder relevance
        20% original retrieval rank

    This prevents the cross-encoder from completely discarding strong
    first-stage retrieval signals from vector/keyword/RRF retrieval.
    """

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_RERANKER_MODEL,
        raw_output_is_logit: bool = True,
        retrieval_weight: float = DEFAULT_RETRIEVAL_WEIGHT,
        passage_chars: int | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        cache_size: int = DEFAULT_CACHE_SIZE,
        remaining_seconds: RemainingSeconds = no_deadline,
    ) -> None:
        """
        Configure the cross-encoder reranker.

        Args:
            model_name:
                Cross-encoder model identifier.

            raw_output_is_logit:
                Whether the ranking blend applies a sigmoid to the
                model output. sentence-transformers' CrossEncoder
                already applies Sigmoid to a one-label model's output,
                so True squeezes the blended cross-encoder term into
                [0.5, 0.73] and lets the 20% rank term weigh more. The
                retrieval gate decides: golden set v2, 2026-12-04, 8
                candidates x 400 chars -- True 90.00% / MRR 0.647,
                False 88.33% / 0.668 (20 full chunks: True 90.00% /
                0.671, False 90.00% / 0.691). True is kept because it
                holds the pass rate; re-run the eval before flipping it.
                min_relevance does not use this: it is compared with
                the model's own probability (_relevance()).

            passage_chars:
                Characters of each chunk sent to the cross-encoder.
                None sends the whole chunk.

            batch_size:
                Pairs per predict() call; the deadline is checked
                between batches.

            cache_size:
                Cached (query, chunk text) scores kept in process.

            retrieval_weight:
                Weight assigned to the original retrieval ranking.
                The remaining weight is assigned to the cross-encoder.

            remaining_seconds:
                Seconds left before the request's deadline (None: no
                deadline), checked between batches. The backend passes
                core.deadline.remaining_seconds.
        """

        if not model_name.strip():
            raise ValueError(
                "Reranker model name cannot be empty.",
            )

        if not 0.0 <= retrieval_weight <= 1.0:
            raise ValueError(
                "retrieval_weight must be between 0.0 and 1.0.",
            )

        if passage_chars is not None and passage_chars <= 0:
            raise ValueError("passage_chars must be greater than zero.")

        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero.")

        self._model_name = model_name
        self._raw_output_is_logit = raw_output_is_logit
        self._retrieval_weight = retrieval_weight
        self._passage_chars = passage_chars
        self._batch_size = batch_size
        self._cache_size = cache_size
        self._remaining_seconds = remaining_seconds
        self._scores: OrderedDict[str, float] = OrderedDict()
        self._scores_lock = threading.Lock()
        # Whether predict() already returns probabilities (a Sigmoid
        # activation on the loaded model); decided by _load().
        self._output_is_probability = True
        self._model: Any | None = None
        self._model_lock = threading.Lock()

        logger.info(
            "Configured reranker model.",
            extra={
                "model": model_name,
                "raw_output_is_logit": raw_output_is_logit,
                "retrieval_weight": retrieval_weight,
            },
        )

    def _load(self) -> Any:
        """
        Lazily load the cross-encoder (sentence-transformers' default
        torch backend).

        Not backend="onnx": that backend needs optimum-onnx, whose
        latest release (0.1.0) caps transformers <4.58, and
        transformers <5.10 carries unfixed HIGH CVEs (CVE-2026-4372,
        CVE-2026-9856). Same model weights, so scores match the ONNX
        backend to float tolerance.

        Model loading is protected so concurrent worker threads do not
        initialize multiple model instances -- same double-checked
        locking as SentenceTransformerEmbeddingProvider._load()
        (rag/embeddings.py), reused as-is rather than a new pattern.
        Callers must invoke this via asyncio.to_thread(), same as
        embeddings.py's call site does -- this method itself stays
        synchronous so it can run in a worker thread.
        """

        if self._model is not None:
            return self._model

        with self._model_lock:
            if self._model is not None:
                return self._model

            try:
                from sentence_transformers import CrossEncoder

                logger.info(
                    "Loading reranker model.",
                    extra={
                        "model": self._model_name,
                    },
                )

                model = load_cached_first(
                    lambda **kwargs: CrossEncoder(self._model_name, **kwargs),
                    model_name=self._model_name,
                )

                activation = getattr(model, "activation_fn", None)
                self._output_is_probability = type(activation).__name__ == "Sigmoid"
                logger.info(
                    "Reranker output scale detected.",
                    extra={
                        "model": self._model_name,
                        "activation": type(activation).__name__,
                        "output_is_probability": self._output_is_probability,
                    },
                )

                self._model = model

                return self._model

            except Exception as exc:
                logger.exception(
                    "Failed to load reranker model.",
                    extra={
                        "model": self._model_name,
                    },
                )

                raise RerankError(
                    message=("Failed to load reranker model " f"'{self._model_name}'."),
                ) from exc

    def warm_up(self) -> None:
        """
        Load the model and score one pair now, synchronously (call it
        in a worker thread). A host warms the reranker at startup so the
        first search doesn't pay the load (a download on an empty model
        cache: 4+ minutes on the dev host, 2026-12-06) inside a request.
        """

        model = self._load()
        model.predict([("warm up", "warm up")], convert_to_numpy=True)

    async def _loaded_model(self) -> Any:
        """
        The model, loading it in a worker thread if needed. While it is
        not loaded yet the wait is bounded by the request deadline (the
        remaining_seconds port): past it, RerankError, so HybridRetriever
        keeps the fused order instead of holding the turn for a model
        load. The load itself goes on in its thread and serves the next
        search.
        """

        if self._model is not None:
            return self._model

        left = self._remaining_seconds()
        if left is None:
            return await asyncio.to_thread(self._load)
        if left <= 0:
            raise RerankError(
                message="Reranking skipped: the model is not loaded and the deadline has passed.",
            )
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._load), timeout=left)
        except TimeoutError as exc:
            raise RerankError(
                message="Reranking skipped: the model did not load before the deadline.",
            ) from exc

    def _normalize_score(
        self,
        value: float,
    ) -> float:
        """
        Normalize model output into a [0, 1] relevance score.
        """

        if not self._raw_output_is_logit:
            return max(
                0.0,
                min(1.0, value),
            )

        if value >= 0:
            z = math.exp(-value)
            return 1.0 / (1.0 + z)

        z = math.exp(value)
        return z / (1.0 + z)

    def _relevance(self, raw: float) -> float:
        """The model's relevance probability (0-1), for min_relevance."""

        if self._output_is_probability:
            return max(0.0, min(1.0, raw))
        return _sigmoid(raw)

    @staticmethod
    def _retrieval_rank_score(
        *,
        rank: int,
        candidate_count: int,
    ) -> float:
        """
        Convert the original retrieval rank into a normalized [0, 1]
        score.

        The first candidate receives 1.0 and the last candidate receives
        0.0 when multiple candidates are present.
        """

        return 1.0 - ((rank - 1) / max(candidate_count - 1, 1))

    def _passage(self, text: str) -> str:
        return text if self._passage_chars is None else text[: self._passage_chars]

    def _cache_key(self, query: str, text: str) -> str:
        digest = hashlib.sha256()
        digest.update(query.encode("utf-8"))
        digest.update(b"\0")
        digest.update(self._passage(text).encode("utf-8"))
        return digest.hexdigest()

    async def _scores_for(
        self,
        *,
        model: Any,
        query: str,
        texts: list[str],
    ) -> list[float]:
        """
        Raw cross-encoder outputs, from the cache where possible.

        Uncached pairs are scored in batches of batch_size, each in a
        worker thread; before every batch the request deadline
        (the remaining_seconds port) is checked, and a passed deadline raises
        RerankError, so HybridRetriever falls back to the fused order
        instead of holding the turn for the rest of the batches.
        """

        keys = [self._cache_key(query, text) for text in texts]
        scores: list[float | None] = []
        with self._scores_lock:
            for key in keys:
                cached = self._scores.get(key)
                if cached is not None:
                    self._scores.move_to_end(key)
                scores.append(cached)

        missing = [index for index, score in enumerate(scores) if score is None]

        for start in range(0, len(missing), self._batch_size):
            left = self._remaining_seconds()
            if left is not None and left <= 0:
                raise RerankError(
                    message="Reranking stopped: the request deadline has passed.",
                )

            batch = missing[start : start + self._batch_size]
            raw_scores = await asyncio.to_thread(
                model.predict,
                [(query, self._passage(texts[index])) for index in batch],
                convert_to_numpy=True,
            )

            if len(raw_scores) != len(batch):
                raise RerankError(
                    message=(
                        "Reranker score count mismatch: "
                        f"expected {len(batch)}, received {len(raw_scores)}."
                    ),
                )

            with self._scores_lock:
                for index, raw in zip(batch, raw_scores, strict=True):
                    score = float(raw)
                    scores[index] = score
                    self._scores[keys[index]] = score
                    self._scores.move_to_end(keys[index])
                while len(self._scores) > self._cache_size:
                    self._scores.popitem(last=False)

        return [score if score is not None else 0.0 for score in scores]

    async def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievalResult],
        top_k: int,
        min_relevance: float = 0.0,
    ) -> list[RetrievalResult]:
        """
        Rerank retrieval candidates using the cross-encoder.

        The existing RetrievalResult objects are preserved. The final
        score combines the normalized cross-encoder relevance with the
        original retrieval rank.

        Args:
            query:
                User/search query.

            candidates:
                Retrieval candidates produced by vector/keyword
                retrieval and RRF fusion.

            top_k:
                Maximum number of results to return.

            min_relevance:
                Candidates whose cross-encoder relevance (0-1, before
                the rank blend) is below this are dropped: they are not
                evidence (settings.llm.rag_min_rerank_score).

        Returns:
            Top-k reranked RetrievalResult objects.

        Raises:
            RerankError:
                If reranking fails.
        """

        if not candidates or top_k <= 0:
            return []

        if not query or not query.strip():
            return []

        try:
            # Offloaded like the predict() call below -- _load() does
            # a real, one-time model download/instantiation (the
            # "30-40s cold load"), which would otherwise run
            # synchronously on the event loop and block every other
            # concurrent request for its entire duration.
            model = await self._loaded_model()

            scores = await self._scores_for(
                model=model,
                query=query,
                texts=[result.chunk.text for result in candidates],
            )

            if len(scores) != len(candidates):
                raise RerankError(
                    message=(
                        "Reranker score count mismatch: "
                        f"expected {len(candidates)}, "
                        f"received {len(scores)}."
                    ),
                )

            candidate_count = len(candidates)
            reranked: list[RetrievalResult] = []

            for rank, (
                result,
                raw_score,
            ) in enumerate(
                zip(
                    candidates,
                    scores,
                    strict=True,
                ),
                start=1,
            ):
                if self._relevance(raw_score) < min_relevance:
                    continue

                cross_encoder_score = self._normalize_score(raw_score)

                retrieval_score = self._retrieval_rank_score(
                    rank=rank,
                    candidate_count=candidate_count,
                )

                combined_score = (
                    1.0 - self._retrieval_weight
                ) * cross_encoder_score + self._retrieval_weight * retrieval_score

                reranked.append(
                    result.with_score(
                        combined_score,
                    ),
                )

            reranked.sort(
                key=lambda result: result.score,
                reverse=True,
            )

            return reranked[:top_k]

        except RerankError:
            logger.exception(
                "Reranking failed.",
                extra={
                    "candidate_count": len(candidates),
                    "top_k": top_k,
                },
            )
            raise

        except asyncio.CancelledError:
            logger.warning(
                "Reranking cancelled.",
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected reranking failure.",
                extra={
                    "candidate_count": len(candidates),
                    "top_k": top_k,
                },
            )

            raise RerankError(
                message="Reranking failed.",
            ) from exc
