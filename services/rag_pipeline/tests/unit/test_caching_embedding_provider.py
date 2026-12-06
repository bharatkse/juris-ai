"""
Unit tests for CachingEmbeddingProvider's cache hit/miss instrumentation.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from rag_pipeline.caching_embedding_provider import CachingEmbeddingProvider
from rag_pipeline.models import EmbeddingMetadata

pytestmark = pytest.mark.asyncio


def _provider(
    *, wrapped: MagicMock, cache: MagicMock, metrics: MagicMock
) -> CachingEmbeddingProvider:
    wrapped.metadata = EmbeddingMetadata(model_name="test-model", dimension=3)

    return CachingEmbeddingProvider(
        wrapped=wrapped,
        cache=cache,
        ttl_seconds=3600,
        metrics=metrics,
    )


async def test_embed_records_a_miss_and_a_hit_for_the_metric_it_reports() -> None:
    """
    First call (nothing cached yet): all misses. Second call with the
    same text (now cached): all hits. The metrics port (CacheMetrics) is
    injected; that the backend's real metrics object fits it is checked
    by mypy where wiring passes it, and by the backend's
    tests/unit/wiring/test_rag_factory.py.
    """

    wrapped = MagicMock()
    wrapped.embed = AsyncMock(return_value=[[0.1, 0.2, 0.3]])

    store: dict[str, list[float]] = {}
    cache = MagicMock()
    cache.get = AsyncMock(side_effect=lambda key: store.get(key))
    cache.set = AsyncMock(side_effect=lambda key, value, ttl: store.__setitem__(key, value))

    metrics = MagicMock()
    mock_record = metrics.record_cache_request
    provider = _provider(wrapped=wrapped, cache=cache, metrics=metrics)

    await provider.embed(texts=["hello"])

    mock_record.assert_called_once_with(result="miss", cache="embedding", count=1)
    mock_record.reset_mock()

    await provider.embed(texts=["hello"])

    mock_record.assert_called_once_with(result="hit", cache="embedding", count=1)


async def test_embed_records_split_hit_and_miss_counts_within_one_batch() -> None:
    """
    A batch with some texts already cached and some not must record
    both a hit count and a miss count for that single embed() call,
    not just one or the other.
    """

    wrapped = MagicMock()
    wrapped.embed = AsyncMock(return_value=[[0.9, 0.9, 0.9]])

    cache = MagicMock()
    cache.get = AsyncMock(side_effect=[[0.1, 0.1, 0.1], None])
    cache.set = AsyncMock()

    metrics = MagicMock()
    mock_record = metrics.record_cache_request
    provider = _provider(wrapped=wrapped, cache=cache, metrics=metrics)

    await provider.embed(texts=["cached-already", "not-cached-yet"])

    mock_record.assert_any_call(result="hit", cache="embedding", count=1)
    mock_record.assert_any_call(result="miss", cache="embedding", count=1)
    assert mock_record.call_count == 2
