"""
The smoke fixture must never index into, or delete, the dev eval corpus.

The dev corpus is ingested from servers/rag_pipeline/tests/datasets/rag/raw_datasets with the
production id scheme (rag/ingestion/ingest_offline.py). The smoke fixture
ingests the same files; it used the same ids, so it re-indexed the dev
rows and its teardown deleted them (every `make test-smoke` emptied the
dev eval corpus). Now each smoke run uses its own ids and may delete only
what it created.
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete, func, select

from adapters.persistence.sqlalchemy.models.knowledge_chunk import KnowledgeChunk
from adapters.persistence.sqlalchemy.models.knowledge_sources import KnowledgeSource
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory
from tests.smoke.conftest import (
    RAW_DATASETS_DIR,
    SMOKE_SOURCE_PREFIX,
    SmokeCleanupError,
    _build_indexing_service,
    cleanup_smoke_sources,
    smoke_rag_data,
)
from wiring.cli.ingest_offline import _build_source

pytestmark = pytest.mark.requires_rag

# The smaller of the two corpus files (27 chunks).
DEV_FILE = RAW_DATASETS_DIR / "reservation-1985.pdf"


async def _non_smoke_chunk_counts() -> dict[str, int]:
    async with session_factory() as session:
        rows = await session.execute(
            select(KnowledgeChunk.knowledge_source_id, func.count()).group_by(
                KnowledgeChunk.knowledge_source_id
            )
        )
    return {
        source_id: count
        for source_id, count in rows.all()
        if not source_id.startswith(SMOKE_SOURCE_PREFIX)
    }


@pytest.mark.asyncio
async def test_the_smoke_fixture_leaves_the_dev_corpus_untouched() -> None:
    await dispose_engine()
    dev_source = _build_source(path=DEV_FILE)  # the dev corpus's own id scheme
    created_dev_source = dev_source.id not in await _non_smoke_chunk_counts()

    try:
        if created_dev_source:
            # A stand-in for the dev corpus when it isn't ingested here.
            await _build_indexing_service().index(source=dev_source)

        baseline = await _non_smoke_chunk_counts()
        assert baseline[dev_source.id] > 0

        async with smoke_rag_data([DEV_FILE]) as data:
            assert data.source_ids
            assert all(source_id.startswith(SMOKE_SOURCE_PREFIX) for source_id in data.source_ids)
            assert dev_source.id not in data.source_ids
            # Indexing the same file didn't touch the dev rows.
            assert await _non_smoke_chunk_counts() == baseline

        # Neither did the teardown.
        assert await _non_smoke_chunk_counts() == baseline

    finally:
        if created_dev_source:
            async with session_factory() as session:
                await session.execute(
                    delete(KnowledgeSource).where(KnowledgeSource.id == dev_source.id)
                )
                await session.commit()
        await dispose_engine()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source_id", "created"),
    [
        # The dev corpus's id for a raw_datasets file: never the smoke run's.
        (_build_source(path=DEV_FILE).id, frozenset()),
        # Created by this run but without the smoke prefix: still refused.
        (
            "ksrc_10a9c099cf784fcfda6a473b6ff271cb",
            frozenset({"ksrc_10a9c099cf784fcfda6a473b6ff271cb"}),
        ),
        # Another smoke run's source.
        (f"{SMOKE_SOURCE_PREFIX}othr0000_abc", frozenset({f"{SMOKE_SOURCE_PREFIX}mine0000_abc"})),
    ],
)
async def test_the_cleanup_refuses_a_source_it_did_not_create(
    source_id: str, created: frozenset[str]
) -> None:
    with pytest.raises(SmokeCleanupError, match="did not create it"):
        await cleanup_smoke_sources(source_ids=(source_id,), created=created)
