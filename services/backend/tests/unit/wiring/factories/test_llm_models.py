"""
The global model list's process objects (wiring/factories/llm_models.py) and
the per-process catalog cache (adapters/persistence/llm_model_catalog.py):
the pick cache is Redis only (unwrapped from the fail-open cache, so a
Redis error is told from a miss), and the catalog reloads after its TTL or
an invalidation, keeping the last one when a read fails.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import MagicMock

from adapters.cache.fail_open import FailOpenCache
from adapters.cache.memory_cache import InMemoryLRUCache
from adapters.cache.redis_cache import RedisCache
from adapters.persistence.llm_model_catalog import ModelCatalogCache
from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from wiring.factories.llm_models import picks_cache


def test_the_pick_cache_is_the_redis_cache_under_the_fail_open_wrapper() -> None:
    redis = RedisCache(client=MagicMock())
    assert picks_cache(FailOpenCache(wrapped=redis, backend="redis")) is redis
    assert picks_cache(redis) is redis


def test_there_is_no_pick_cache_with_the_in_process_cache() -> None:
    memory = InMemoryLRUCache()
    assert picks_cache(FailOpenCache(wrapped=memory, backend="memory")) is None
    assert picks_cache(memory) is None


class _Sessions:
    """A session factory whose sessions list ``rows`` (or raise ``error``)."""

    def __init__(self) -> None:
        self.rows: list[LLMProviderModel] = []
        self.error: Exception | None = None
        self.reads = 0

    def __call__(self) -> Any:
        @asynccontextmanager
        async def session() -> AsyncIterator[Any]:
            self.reads += 1
            if self.error is not None:
                raise self.error
            result = MagicMock()
            result.scalars.return_value.all.return_value = list(self.rows)
            fake = MagicMock()

            async def execute(*args: Any, **kwargs: Any) -> Any:
                return result

            fake.execute = execute
            yield fake

        return session()


def _row(model: str) -> LLMProviderModel:
    return LLMProviderModel(id=f"lpm_{model}", provider="groq", model=model, status="ready")


async def test_the_catalog_is_read_once_per_ttl_and_again_after_an_invalidation() -> None:
    sessions, now = _Sessions(), [0.0]
    sessions.rows = [_row("a")]
    cache = ModelCatalogCache(session_factory=sessions, ttl_s=60, clock=lambda: now[0])

    assert [m.model for m in (await cache.catalog()).models] == ["a"]
    sessions.rows = [_row("a"), _row("b")]
    now[0] = 30.0
    assert len((await cache.catalog()).models) == 1
    assert sessions.reads == 1

    cache.invalidate("groq")
    assert len((await cache.catalog()).models) == 2
    now[0] = 200.0
    await cache.catalog()
    assert sessions.reads == 3


async def test_a_failed_read_keeps_the_last_catalog() -> None:
    sessions = _Sessions()
    sessions.rows = [_row("a")]
    cache = ModelCatalogCache(session_factory=sessions, ttl_s=0)
    await cache.catalog()

    sessions.error = RuntimeError("db down")
    assert [m.model for m in (await cache.catalog()).models] == ["a"]
