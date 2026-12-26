from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio
from juris_rag import (
    ChunkMapper,
    CrossEncoderReranker,
    DocumentSource,
    HybridRetriever,
    IndexedRepresentation,
    PgVectorStore,
    PostgresKeywordStore,
    RAGIndexer,
    SentenceTransformerEmbeddingProvider,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.knowledge_sources import KnowledgeSource
from adapters.persistence.sqlalchemy.repositories.rag_retrieval import (
    RAGRetrievalRepository,
)
from adapters.persistence.sqlalchemy.session import (
    admin_engine,
    dispose_engine,
    engine,
    session_factory,
)
from application.services.knowledge_chunk_indexing import KnowledgeIndexingService
from application.services.offline_ingestion import OfflineIngestionService
from tests.db_guard import (
    NonDisposableDatabaseError,
    NotPostgresError,
    require_test_postgres,
)
from wiring.factories.rag import build_content_sanitizer, build_keyword_store, build_vector_store

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# The golden corpus lives with the RAG package (packages/rag/tests/datasets/).
RAW_DATASETS_DIR = (
    PROJECT_ROOT.parents[1] / "packages" / "rag" / "tests" / "datasets" / "rag" / "raw_datasets"
)

# Every knowledge source the smoke tests create starts with this, then a
# per-run id. The dev eval corpus is ingested from the same files with
# ksrc_<sha256(path)[:32]> (wiring/cli/ingest_offline.py); the smoke
# tests used that same scheme, so they re-indexed the dev rows in place
# and their teardown deleted them.
SMOKE_SOURCE_PREFIX = "ksrc_smoke_"


@pytest.fixture(scope="session", autouse=True)
def _disposable_database_only() -> None:
    """
    These tests write to and clean up a real database: stop the run before
    any test starts unless it is Postgres and a disposable test database
    (tests/db_guard.py).
    """

    try:
        for database_engine in (engine, admin_engine):
            require_test_postgres(database_engine, purpose="the smoke suite")
    except (NonDisposableDatabaseError, NotPostgresError) as exc:
        pytest.exit(str(exc), returncode=3)


class SmokeCleanupError(AssertionError):
    """The smoke cleanup was asked to delete a source it didn't create."""


def smoke_source_id(*, run_id: str, path: Path) -> str:
    """A source id no other ingestion (dev corpus, other runs) can produce."""

    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:20]
    return f"{SMOKE_SOURCE_PREFIX}{run_id}_{digest}"


@dataclass(frozen=True)
class SmokeRagData:
    run_id: str
    source_ids: tuple[str, ...]
    sources: tuple[DocumentSource, ...]
    results: tuple[IndexedRepresentation, ...]
    indexing_service: KnowledgeIndexingService


@dataclass(frozen=True)
class RAGSmokeEnvironment:
    """
    Shared RAG smoke-test state.

    The environment is created once per pytest session and reused by
    every RAG smoke-test module.
    """

    source_paths: tuple[Path, ...]
    source_ids: tuple[str, ...]
    sources: tuple[DocumentSource, ...]

    indexing_service: KnowledgeIndexingService

    embedding_provider: SentenceTransformerEmbeddingProvider
    retrieval_vector_store: PgVectorStore
    keyword_store: PostgresKeywordStore
    reranker: CrossEncoderReranker
    hybrid_retriever: HybridRetriever

    results: tuple[IndexedRepresentation, ...]

    retrieval_repository: RAGRetrievalRepository
    session: AsyncSession


def _find_legal_documents() -> tuple[Path, ...]:
    """
    Find all supported legal documents under raw_datasets/.
    """

    supported_extensions = {
        ".pdf",
        ".docx",
        ".txt",
        ".md",
        ".html",
        ".htm",
    }

    candidates = tuple(
        sorted(
            path
            for path in RAW_DATASETS_DIR.rglob("*")
            if path.is_file() and path.suffix.lower() in supported_extensions
        )
    )

    if not candidates:
        pytest.fail(
            "No legal source documents found under raw_datasets/. "
            "Add at least one legal document before running "
            "the RAG smoke tests."
        )

    return candidates


def _build_indexing_service() -> KnowledgeIndexingService:
    """
    Build the existing production ingestion/indexing pipeline.

    The indexing vector store does not require retrieval repository
    configuration because it is only used for persistence.
    """

    embedding_provider = SentenceTransformerEmbeddingProvider()

    vector_store = build_vector_store()

    indexer = RAGIndexer(
        embedding_provider=embedding_provider,
        vector_store=vector_store,
    )

    ingestion_service = OfflineIngestionService(sanitizer=build_content_sanitizer())

    return KnowledgeIndexingService(
        ingestion_service=ingestion_service,
        chunk_mapper=ChunkMapper(),
        indexer=indexer,
    )


@pytest_asyncio.fixture(
    scope="session",
    loop_scope="session",
)
async def rag_smoke_environment() -> RAGSmokeEnvironment:
    """
    Create the shared RAG smoke-test environment.

    All legal documents under raw_datasets/ are indexed exactly once
    for the pytest session.

    The retrieval repository and its SQLAlchemy session remain alive
    for the lifetime of the smoke-test environment.
    """

    # This fixture runs under its own session-scoped loop (see the
    # loop_scope="session" pin above and on the tests that consume it),
    # separate from the function-scoped loop every other test in the
    # suite now gets by default. session_factory's shared engine may
    # still be holding connections checked out under one of those
    # earlier per-function loops -- discard them before first use here,
    # or SQLAlchemy raises "Future ... attached to a different loop".
    await dispose_engine()

    source_paths = _find_legal_documents()

    async with smoke_rag_data(source_paths) as data:
        environment = await _build_environment(source_paths=source_paths, data=data)
        try:
            yield environment
        finally:
            await environment.session.close()

    # Symmetric with the dispose_engine() call above: connections opened
    # under this fixture's session-scoped loop must not be handed back out
    # once control returns to function-scoped tests running under their
    # own, different loops.
    await dispose_engine()


async def _build_environment(
    *,
    source_paths: tuple[Path, ...],
    data: SmokeRagData,
) -> RAGSmokeEnvironment:
    session = session_factory()

    retrieval_repository = RAGRetrievalRepository(
        session=session,
    )

    retrieval_vector_store = build_vector_store()

    embedding_provider = SentenceTransformerEmbeddingProvider()

    keyword_store = build_keyword_store()

    reranker = CrossEncoderReranker()

    hybrid_retriever = HybridRetriever(
        embedding_provider=embedding_provider,
        vector_store=retrieval_vector_store,
        keyword_store=keyword_store,
        reranker=reranker,
    )

    return RAGSmokeEnvironment(
        source_paths=source_paths,
        source_ids=data.source_ids,
        sources=data.sources,
        indexing_service=data.indexing_service,
        embedding_provider=embedding_provider,
        retrieval_vector_store=retrieval_vector_store,
        keyword_store=keyword_store,
        reranker=reranker,
        hybrid_retriever=hybrid_retriever,
        results=data.results,
        retrieval_repository=retrieval_repository,
        session=session,
    )


@asynccontextmanager
async def smoke_rag_data(source_paths: Sequence[Path]) -> AsyncIterator[SmokeRagData]:
    """
    Index ``source_paths`` under fresh smoke-only source ids, yield them,
    then delete exactly those sources (their chunks and embeddings
    cascade) and nothing else.

    Refuses to start if any of its ids already exists: a collision would
    mean indexing into, and then deleting, someone else's rows.
    """

    run_id = uuid.uuid4().hex[:8]
    sources = tuple(
        DocumentSource(id=smoke_source_id(run_id=run_id, path=path), location=str(path.resolve()))
        for path in source_paths
    )
    source_ids = tuple(source.id for source in sources)

    async with session_factory() as session:
        existing = (
            (
                await session.execute(
                    select(KnowledgeSource.id).where(KnowledgeSource.id.in_(source_ids))
                )
            )
            .scalars()
            .all()
        )
    if existing:
        raise SmokeCleanupError(f"Smoke source ids already exist, refusing to index: {existing}")

    indexing_service = _build_indexing_service()
    created: list[str] = []
    results: list[IndexedRepresentation] = []

    try:
        for source in sources:
            # Recorded before indexing: a failure halfway through can still
            # leave this source's rows behind, and they are ours to remove.
            created.append(source.id)
            result = await indexing_service.index(source=source)

            assert result.chunk_count > 0, (
                "RAG ingestion completed but produced zero chunks " f"for source: {source.id}"
            )
            assert result.embedding_model, (
                "RAG ingestion completed without an embedding model " f"for source: {source.id}"
            )
            assert result.embedding_dimension > 0, (
                "RAG ingestion completed with an invalid embedding "
                f"dimension for source: {source.id}"
            )
            results.append(result)

        yield SmokeRagData(
            run_id=run_id,
            source_ids=source_ids,
            sources=sources,
            results=tuple(results),
            indexing_service=indexing_service,
        )
    finally:
        await cleanup_smoke_sources(source_ids=tuple(created), created=frozenset(created))


def _check_deletable(source_ids: Sequence[str], created: frozenset[str]) -> None:
    for source_id in source_ids:
        if source_id not in created or not source_id.startswith(SMOKE_SOURCE_PREFIX):
            raise SmokeCleanupError(
                f"Refusing to delete knowledge source {source_id!r}: "
                "the smoke fixture did not create it."
            )


async def cleanup_smoke_sources(
    *,
    source_ids: tuple[str, ...],
    created: frozenset[str],
) -> None:
    """
    Delete the smoke run's own sources. Every id must be one this run
    created (SmokeCleanupError otherwise, before anything is deleted).
    """

    _check_deletable(source_ids, created)
    if not source_ids:
        return

    async with session_factory() as session:
        await session.execute(
            delete(KnowledgeSource).where(KnowledgeSource.id.in_(source_ids)),
        )
        await session.commit()
