"""
Cache-wrapping decorator for EmbeddingProviderProtocol.

Embeddings for a given (model, text) pair are fully deterministic --
pure feed-forward inference, no sampling involved -- making them a
safe, unconditional caching candidate (unlike LLM-judge calls, which
are only deterministic-in-practice via temperature=0.0; see
wiring/factories/evaluation.py::build_llm_judge()).

Wraps rag_pipeline.hybrid_retriever's query embedding, agentic.evaluation.
similarity's answer/evidence embedding, and rag_pipeline.indexer's ingestion-time
embedding -- all three share the one process-lifetime instance built in
wiring/factories/rag.py, so wrapping it there covers all three call
sites with a single change.

The cache it's given fails open in production (wiring/factories/cache.py
wraps Redis in adapters/cache/fail_open.FailOpenCache): an unreachable
Redis is a miss, so embeddings are computed rather than failing.
"""

from __future__ import annotations

import hashlib
from typing import cast

from rag_pipeline.models import EmbeddingMetadata
from rag_pipeline.ports import NOOP_METRICS, CacheMetrics, EmbeddingCache
from rag_pipeline.protocols.embedding_provider import EmbeddingProviderProtocol

_CACHE_KEY_VERSION = "v1"


class CachingEmbeddingProvider:
    """
    Memoizes embed() per-text against a shared cache (the EmbeddingCache
    port; the backend passes its AbstractCache).

    embed() checks the cache for every text in the batch, sends only
    the cache misses to the wrapped provider in one batch call (never
    one-by-one -- preserves the wrapped provider's own batching), then
    merges and back-fills the cache, preserving input order throughout.
    """

    def __init__(
        self,
        *,
        wrapped: EmbeddingProviderProtocol,
        cache: EmbeddingCache,
        ttl_seconds: int,
        metrics: CacheMetrics = NOOP_METRICS,
    ) -> None:
        self._wrapped = wrapped
        self._cache = cache
        self._ttl_seconds = ttl_seconds
        self._metrics = metrics

    @property
    def metadata(self) -> EmbeddingMetadata:
        return self._wrapped.metadata

    def _cache_key(self, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()

        return f"jurisai:cache:embed:{_CACHE_KEY_VERSION}:{self.metadata.model_name}:{digest}"

    async def embed(
        self,
        *,
        texts: list[str],
    ) -> list[list[float]]:
        if not texts:
            return await self._wrapped.embed(texts=texts)

        keys = [self._cache_key(text) for text in texts]
        cached = [await self._cache.get(key) for key in keys]

        miss_indices = [index for index, value in enumerate(cached) if value is None]

        hit_count = len(texts) - len(miss_indices)

        if hit_count:
            self._metrics.record_cache_request(result="hit", cache="embedding", count=hit_count)

        if miss_indices:
            self._metrics.record_cache_request(
                result="miss", cache="embedding", count=len(miss_indices)
            )
            miss_texts = [texts[index] for index in miss_indices]

            computed = await self._wrapped.embed(texts=miss_texts)

            for index, vector in zip(miss_indices, computed, strict=True):
                cached[index] = vector

                await self._cache.set(
                    keys[index],
                    vector,
                    ttl=self._ttl_seconds,
                )

        # Every None (miss) was filled from `computed` above.
        return cast(list[list[float]], cached)

    async def embed_one(
        self,
        *,
        text: str,
    ) -> list[float]:
        # Routed through this class's own (cached) embed(), not
        # self._wrapped.embed_one() -- the wrapped provider's
        # embed_one() calls its OWN embed(), bypassing this cache
        # entirely if called directly.
        vectors = await self.embed(texts=[text])

        return vectors[0]
