"""
One model-list runner per provider across workers (AdvisoryLock, real
Postgres): two holders on their own connections, as two API workers would
be. While one holds a provider's lock the other is refused at once (it
skips, never waits); another provider is independent; the lock is free
again once released. Writes nothing. The service's skip on a refused lock:
tests/unit/application/services/test_llm_model_sync.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from adapters.persistence.sqlalchemy.advisory_lock import AdvisoryLock
from config.settings import get_settings
from wiring.factories.llm_models import SYNC_LOCK_PREFIX


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(get_settings().async_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


async def test_only_one_worker_runs_a_provider_at_a_time(engine: AsyncEngine) -> None:
    first = AdvisoryLock(engine=engine, prefix=SYNC_LOCK_PREFIX)
    second = AdvisoryLock(engine=engine, prefix=SYNC_LOCK_PREFIX)
    holding, release = asyncio.Event(), asyncio.Event()

    async def run() -> bool:
        async with first.hold("groq") as held:
            holding.set()
            await release.wait()
            return held

    task = asyncio.create_task(run())
    await asyncio.wait_for(holding.wait(), timeout=10)

    async with second.hold("groq") as held:
        assert held is False
    async with second.hold("xai") as held:
        assert held is True

    release.set()
    assert await task is True
    async with second.hold("groq") as held:
        assert held is True
