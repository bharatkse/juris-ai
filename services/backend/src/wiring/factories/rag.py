"""
RAG pipeline composition.

Builds the embedding model, reranker model, HybridRetriever (query
path), and RAGIndexer (ingestion path) ONCE, at application
startup.

Critical: HybridRetriever and RAGIndexer must share the SAME
EmbeddingProvider instance, not one each. The embedding model is
process-lifetime and expensive to load — two separate
SentenceTransformerEmbeddingProvider() instances would each lazy-load
their own copy of the model into memory the first time they're used,
doubling memory for zero benefit. This was a real risk the first time
RAGIndexer was going to be wired in, since factories/rag.py only
ever built one for HybridRetriever.

PgVectorStore is cheap (just holds session_factory) so sharing one
instance between retriever and indexer isn't required for the same
reason, but is still done here for consistency — one object graph,
not two parallel ones touching the same table.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from juris_rag import (
    CachingEmbeddingProvider,
    CrossEncoderReranker,
    HybridRetriever,
    PgVectorStore,
    PostgresKeywordStore,
    RAGIndexer,
    SentenceTransformerEmbeddingProvider,
)

from adapters.observability.metrics import metrics
from adapters.observability.tracing import span
from application.services.rag_index_persistence import RAGIndexPersistenceService
from core.deadline import remaining_seconds
from core.embeddings import DEFAULT_EMBEDDING_DIMENSION, DEFAULT_EMBEDDING_MODEL
from core.runtime_config import current_runtime_config
from core.security.content_sanitizer import SecuritySanitizer
from wiring.rag_errors import IndexPersistenceErrors, SanitizerErrors
from wiring.rag_persistence import RetrievalRepositories

if TYPE_CHECKING:
    from adapters.cache.base import AbstractCache
    from config.settings import Settings


@dataclass(frozen=True, slots=True)
class RAGPipeline:
    """
    Groups the query-path and ingestion-path entry points that share
    the same underlying models/store — built together so that sharing
    is structural (one function builds both), not just a convention
    someone has to remember to follow.
    """

    hybrid_retriever: HybridRetriever
    rag_indexer: RAGIndexer
    # Exposed so other consumers needing text-similarity (e.g. the
    # agentic answer evaluator) can reuse this same process-lifetime
    # instance instead of loading a second copy of the model. It also fits
    # the backend's own contract (core.embeddings.EmbeddingProviderProtocol),
    # which is what those consumers depend on (wiring/rag_contracts.py).
    embedding_provider: CachingEmbeddingProvider
    # Loads both models now (blocking; run in a worker thread). Building
    # the pipeline only constructs them; their weights load on first use
    # unless this is called (RagRuntime.warm_up(), at startup).
    warm_up: Callable[[], None]


def _rerank_settings() -> tuple[int | None, float]:
    config = current_runtime_config()
    return config.rag_rerank_max_candidates, config.rag_min_rerank_score


def build_content_sanitizer() -> SanitizerErrors:
    """
    The sanitizer RAG ingestion scans each block with: the backend's
    SecuritySanitizer (core/security/content_sanitizer.py), behind
    juris_rag's ContentSanitizer port.
    """

    return SanitizerErrors(SecuritySanitizer())


def build_vector_store() -> PgVectorStore:
    """
    The pgvector store, with the backend's persistence behind
    juris_rag's ports: RAGIndexPersistenceService for writes,
    RAGRetrievalRepository (one app-role session per query) for reads.
    """

    return PgVectorStore(
        # Its core RAGError reaches the store as the pipeline's RAGError.
        index_persistence_service=IndexPersistenceErrors(RAGIndexPersistenceService()),
        repository_factory=RetrievalRepositories(),
    )


def build_keyword_store() -> PostgresKeywordStore:
    """The full-text store, reading through RAGRetrievalRepository."""

    return PostgresKeywordStore(repository_factory=RetrievalRepositories())


def _rerank_seconds_left() -> float | None:
    """
    The reranker's deadline port: what is left of the chat turn's deadline
    (core/deadline.py) less turn.answer_reserve_s, so a search stops
    reranking (or waiting for the model to load) while the answer still
    fits in the turn. Measured 2026-12-07: waiting until the turn
    deadline itself for a model still loading left the answer no time.
    None outside a turn (the retrieval evaluation): no limit.
    """

    left = remaining_seconds()
    if left is None:
        return None
    return left - current_runtime_config().turn_answer_reserve_s


def build_reranker(*, settings: Settings) -> CrossEncoderReranker:
    """
    The cross-encoder as configured for serving, shared with the
    retrieval evaluation so the eval gates measure the same settings.
    """

    return CrossEncoderReranker(
        passage_chars=settings.llm.rag_rerank_passage_chars,
        # The chat turn's deadline less the answer reserve, checked
        # between batches and while the model loads: juris_rag's
        # deadline port.
        remaining_seconds=_rerank_seconds_left,
    )


def build_rag_pipeline(*, settings: Settings, cache: AbstractCache) -> RAGPipeline:
    # Built ONCE, shared by both the retriever and the indexer below.
    # Wrapped with the shared cache here, before being handed to
    # anything -- covers HybridRetriever's query embedding,
    # RAGIndexer's ingestion embedding, and (via ClientContainer.
    # embedding_provider) the agentic answer evaluator's similarity
    # calls, all from this one construction point.
    embedder = SentenceTransformerEmbeddingProvider(
        # The model and dimension are the backend's (core/embeddings.py).
        model_name=DEFAULT_EMBEDDING_MODEL,
        dimension=DEFAULT_EMBEDDING_DIMENSION,
    )
    reranker = build_reranker(settings=settings)
    embedding_provider = CachingEmbeddingProvider(
        wrapped=embedder,
        cache=cache,
        ttl_seconds=settings.security.CACHE_TTL_SECONDS,
        metrics=metrics,
    )
    vector_store = build_vector_store()

    hybrid_retriever = HybridRetriever(
        embedding_provider=embedding_provider,
        vector_store=vector_store,
        keyword_store=build_keyword_store(),
        reranker=reranker,
        rrf_k=settings.llm.rag_rrf_k,
        rerank_candidates=settings.llm.rag_rerank_candidates,
        min_rerank_score=settings.llm.rag_min_rerank_score,
        # Runtime settings, read per search (config/runtime_settings.py).
        rerank_settings=_rerank_settings,
        # juris_rag's observability ports (juris_rag.ports).
        metrics=metrics,
        span=span,
    )

    rag_indexer = RAGIndexer(
        embedding_provider=embedding_provider,
        vector_store=vector_store,
        batch_size=settings.llm.rag_chunk_size,
    )

    def warm_up() -> None:
        embedder.warm_up()
        reranker.warm_up()

    return RAGPipeline(
        hybrid_retriever=hybrid_retriever,
        rag_indexer=rag_indexer,
        embedding_provider=embedding_provider,
        warm_up=warm_up,
    )
