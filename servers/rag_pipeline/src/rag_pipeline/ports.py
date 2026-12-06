"""
Ports: what rag_pipeline needs from its host, as Protocols.

rag_pipeline imports nothing from the backend. Everything it used to
import from there is a port defined here, which the backend implements
and injects from its composition root (servers/backend/src/wiring/).
Each port has a no-op or neutral default so the package also runs on
its own (tests, offline tools); the backend always passes the real one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, AbstractContextManager, contextmanager
from typing import Any, Literal, Protocol

# ---------------------------------------------------------------------------
# Persistence (retrieval queries)
#
# The schema, the SQLAlchemy models, the queries (RAGRetrievalRepository)
# and the Alembic migrations stay in the backend. PgVectorStore and
# PostgresKeywordStore ask a RetrievalRepositoryFactory for a repository
# scoped to one database session per operation, and read the rows it
# returns through the structural protocols below (the backend's
# KnowledgeChunk / KnowledgeEmbedding models satisfy them as they are).
# Writes go through rag_pipeline.protocols.index_persistence.
# ---------------------------------------------------------------------------


class ChunkRow(Protocol):
    """A stored chunk (the backend's KnowledgeChunk)."""

    @property
    def id(self) -> str: ...

    @property
    def knowledge_source_id(self) -> str: ...

    @property
    def text(self) -> str: ...

    @property
    def chunk_metadata(self) -> dict[str, Any]: ...

    @property
    def embeddings(self) -> Sequence[EmbeddingRow]: ...


class EmbeddingRow(Protocol):
    """A stored embedding (the backend's KnowledgeEmbedding)."""

    @property
    def chunk(self) -> ChunkRow: ...

    @property
    def embedding_model(self) -> str: ...

    @property
    def embedding_dimension(self) -> int: ...

    @property
    def embedding(self) -> Sequence[float]: ...


class RetrievalRepository(Protocol):
    """
    Read-only retrieval queries, run in PostgreSQL (the backend's
    RAGRetrievalRepository): vector similarity and full-text search, each
    returning (row, score) pairs, best first.
    """

    async def vector_search(
        self,
        *,
        vector: list[float],
        top_k: int,
        embedding_model: str,
        metadata_filters: dict[str, Any] | None = None,
    ) -> Sequence[tuple[EmbeddingRow, float]]: ...

    async def keyword_search(
        self,
        *,
        query: str,
        top_k: int,
        metadata_filters: dict[str, Any] | None = None,
    ) -> Sequence[tuple[ChunkRow, float]]: ...


# Opens one database session per call and yields a repository bound to it;
# the session closes when the block exits. The rows come back fully loaded
# (the repository eager-loads the relationships), so the stores map them
# after the session has closed, as before the extraction.
RetrievalRepositoryFactory = Callable[[], AbstractAsyncContextManager[RetrievalRepository]]


# ---------------------------------------------------------------------------
# Content sanitizer
# ---------------------------------------------------------------------------


class SanitizedText(Protocol):
    """A sanitizer's verdict on one block of text."""

    @property
    def clean_text(self) -> str: ...

    @property
    def is_safe(self) -> bool: ...

    @property
    def threats(self) -> Sequence[object]: ...


class ContentSanitizer(Protocol):
    """
    Canonicalizes and security-scans each parsed block before validation
    and chunking (IngestionPipeline). The backend passes the same
    SecuritySanitizer its web and parser tools use
    (core/security/content_sanitizer.py); an unexpected failure must
    surface as rag_pipeline.errors.SanitizationError.
    """

    def sanitize_and_scan(self, text: str) -> SanitizedText: ...


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


class EmbeddingCache(Protocol):
    """
    Key-value cache for embedding vectors (CachingEmbeddingProvider). The
    backend passes its shared cache (adapters/cache: in-process, or Redis
    that fails open, so an unreachable cache is a miss, never an error).
    """

    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl: int = 3600) -> None: ...


# ---------------------------------------------------------------------------
# Request deadline
# ---------------------------------------------------------------------------

# Seconds left before the current request's deadline, or None when there is
# none. The backend passes core.deadline.remaining_seconds (a contextvar
# set per chat turn); offline callers have no deadline.
RemainingSeconds = Callable[[], float | None]


def no_deadline() -> float | None:
    return None


# ---------------------------------------------------------------------------
# Observability
# ---------------------------------------------------------------------------


class RetrievalMetrics(Protocol):
    """Counts hybrid searches by the mode they ran in (full or degraded)."""

    def record_retrieval(self, *, mode: str) -> None: ...


class CacheMetrics(Protocol):
    """Counts embedding-cache lookups (hits and misses)."""

    def record_cache_request(
        self,
        *,
        result: Literal["hit", "miss"],
        cache: str,
        count: int = 1,
    ) -> None: ...


class SpanLike(Protocol):
    """The part of an OpenTelemetry span rag_pipeline uses."""

    def set_attribute(self, key: str, value: Any) -> None: ...


class SpanFactory(Protocol):
    """
    Opens a span around a block: span(name, attributes=...) as a context
    manager yielding the span. The backend passes
    adapters.observability.tracing.span (records an exception, then
    re-raises).
    """

    def __call__(
        self,
        name: str,
        *,
        attributes: dict[str, Any] | None = None,
    ) -> AbstractContextManager[SpanLike]: ...


class _NoopMetrics:
    def record_retrieval(self, *, mode: str) -> None:
        return None

    def record_cache_request(
        self,
        *,
        result: Literal["hit", "miss"],
        cache: str,
        count: int = 1,
    ) -> None:
        return None


class _NoopSpan:
    def set_attribute(self, key: str, value: Any) -> None:
        return None


@contextmanager
def _noop_span(
    name: str,
    *,
    attributes: dict[str, Any] | None = None,
) -> Iterator[SpanLike]:
    yield _NoopSpan()


# Satisfies both RetrievalMetrics and CacheMetrics.
NOOP_METRICS = _NoopMetrics()
noop_span: SpanFactory = _noop_span
