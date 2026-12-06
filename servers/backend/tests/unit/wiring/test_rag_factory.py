from types import SimpleNamespace
from unittest.mock import MagicMock

from rag_pipeline.hybrid_retriever import HybridRetriever
from rag_pipeline.indexer import RAGIndexer
from rag_pipeline.keyword_store import PostgresKeywordStore
from rag_pipeline.pgvector_store import PgVectorStore

from adapters.observability.metrics import metrics as app_metrics
from adapters.observability.tracing import span as app_span
from application.services.rag_index_persistence import RAGIndexPersistenceService
from core.deadline import remaining_seconds
from core.embeddings import DEFAULT_EMBEDDING_DIMENSION, DEFAULT_EMBEDDING_MODEL
from wiring.factories.rag import build_keyword_store, build_rag_pipeline, build_vector_store
from wiring.rag_errors import IndexPersistenceErrors
from wiring.rag_persistence import RetrievalRepositories


def test_build_rag_pipeline_shares_embedding_and_vector_store(monkeypatch):
    embedding_provider = MagicMock(name="embedding_provider")
    vector_store = MagicMock(name="vector_store")
    keyword_store = MagicMock(name="keyword_store")
    reranker = MagicMock(name="reranker")

    embedding_provider.metadata = SimpleNamespace(
        model_name="test-embedding",
        dimension=384,
    )

    monkeypatch.setattr(
        "wiring.factories.rag.SentenceTransformerEmbeddingProvider",
        lambda **_: embedding_provider,
    )
    monkeypatch.setattr(
        "wiring.factories.rag.build_vector_store",
        lambda: vector_store,
    )
    monkeypatch.setattr(
        "wiring.factories.rag.build_keyword_store",
        lambda: keyword_store,
    )
    monkeypatch.setattr(
        "wiring.factories.rag.CrossEncoderReranker",
        lambda **_: reranker,
    )

    settings = SimpleNamespace(
        llm=SimpleNamespace(
            rag_rrf_k=60,
            rag_rerank_candidates=8,
            rag_rerank_passage_chars=400,
            rag_min_rerank_score=0.3,
            rag_chunk_size=32,
        ),
        security=SimpleNamespace(
            CACHE_TTL_SECONDS=604_800,
        ),
    )

    cache = MagicMock(name="cache")

    pipeline = build_rag_pipeline(settings=settings, cache=cache)

    assert isinstance(pipeline.hybrid_retriever, HybridRetriever)
    assert isinstance(pipeline.rag_indexer, RAGIndexer)

    # The shared embedding_provider is now wrapped in
    # CachingEmbeddingProvider (wiring/factories/rag.py) -- both
    # hybrid_retriever and rag_indexer must receive the SAME wrapper
    # instance (still true sharing, just one layer removed from the
    # raw mock) so caching applies uniformly across both.
    caching_provider = pipeline.hybrid_retriever._embedding_provider

    assert caching_provider._wrapped is embedding_provider
    assert caching_provider._cache is cache
    assert pipeline.hybrid_retriever._vector_store is vector_store
    assert pipeline.hybrid_retriever._keyword_store is keyword_store
    assert pipeline.hybrid_retriever._reranker is reranker

    assert pipeline.rag_indexer._embedding_provider is caching_provider
    assert pipeline.rag_indexer._vector_store is vector_store

    # rag_pipeline's observability ports (rag_pipeline.ports) get the
    # backend's real OpenTelemetry metrics and tracing helper.
    assert pipeline.hybrid_retriever._metrics is app_metrics
    assert pipeline.hybrid_retriever._span is app_span
    assert caching_provider._metrics is app_metrics


def test_build_rag_pipeline_creates_separate_keyword_store_and_reranker(
    monkeypatch,
):
    embedding_provider = MagicMock(name="embedding_provider")
    vector_store = MagicMock(name="vector_store")
    keyword_store = MagicMock(name="keyword_store")
    reranker = MagicMock(name="reranker")

    embedding_provider.metadata = SimpleNamespace(
        model_name="test-embedding",
        dimension=384,
    )

    embedding_factory = MagicMock(return_value=embedding_provider)
    vector_factory = MagicMock(return_value=vector_store)
    keyword_factory = MagicMock(return_value=keyword_store)
    reranker_factory = MagicMock(return_value=reranker)

    monkeypatch.setattr(
        "wiring.factories.rag.SentenceTransformerEmbeddingProvider",
        embedding_factory,
    )
    monkeypatch.setattr(
        "wiring.factories.rag.build_vector_store",
        vector_factory,
    )
    monkeypatch.setattr(
        "wiring.factories.rag.build_keyword_store",
        keyword_factory,
    )
    monkeypatch.setattr(
        "wiring.factories.rag.CrossEncoderReranker",
        reranker_factory,
    )

    settings = SimpleNamespace(
        llm=SimpleNamespace(
            rag_rrf_k=60,
            rag_rerank_candidates=8,
            rag_rerank_passage_chars=400,
            rag_min_rerank_score=0.3,
            rag_chunk_size=32,
        ),
        security=SimpleNamespace(
            CACHE_TTL_SECONDS=604_800,
        ),
    )

    cache = MagicMock(name="cache")

    pipeline = build_rag_pipeline(settings=settings, cache=cache)

    # The backend's default model and dimension (core/embeddings.py).
    embedding_factory.assert_called_once_with(
        model_name=DEFAULT_EMBEDDING_MODEL, dimension=DEFAULT_EMBEDDING_DIMENSION
    )
    vector_factory.assert_called_once_with()
    keyword_factory.assert_called_once_with()
    reranker_factory.assert_called_once_with(passage_chars=400, remaining_seconds=remaining_seconds)

    caching_provider = pipeline.hybrid_retriever._embedding_provider

    assert caching_provider._wrapped is embedding_provider
    assert pipeline.rag_indexer._embedding_provider is caching_provider

    assert pipeline.hybrid_retriever._vector_store is vector_store
    assert pipeline.rag_indexer._vector_store is vector_store

    assert pipeline.hybrid_retriever._keyword_store is keyword_store
    assert pipeline.hybrid_retriever._reranker is reranker

    assert pipeline.hybrid_retriever._rrf_k == 60
    assert pipeline.rag_indexer._batch_size == 32


def test_the_stores_get_the_backend_persistence_behind_rag_pipeline_ports():
    """
    The schema, queries and write service stay in the backend: the stores
    get RAGIndexPersistenceService for writes and RetrievalRepositories
    (RAGRetrievalRepository, one session per query) for reads.
    """

    vector_store = build_vector_store()
    keyword_store = build_keyword_store()

    assert isinstance(vector_store, PgVectorStore)
    # Wrapped so a core RAGError reaches the store as the pipeline's
    # (wiring/rag_errors.py).
    assert isinstance(vector_store._index_persistence_service, IndexPersistenceErrors)
    assert isinstance(vector_store._index_persistence_service._service, RAGIndexPersistenceService)
    assert isinstance(vector_store._repository_factory, RetrievalRepositories)
    assert isinstance(keyword_store, PostgresKeywordStore)
    assert isinstance(keyword_store._repository_factory, RetrievalRepositories)
