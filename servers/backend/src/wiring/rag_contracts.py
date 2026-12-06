"""
Static proof that rag_pipeline's types fit the backend's contracts.

The backend's code depends on its own contracts (core/embeddings.py,
core/retrieval.py), not on rag_pipeline's, so RAG_ENABLED=false never
imports the package. These assignments are only type-checked (mypy, `make
type-check`); nothing here runs or imports rag_pipeline at runtime. A
change on either side that breaks the fit fails the type check.
tests/unit/wiring/test_rag_contracts.py checks the same at runtime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from rag_pipeline.caching_embedding_provider import CachingEmbeddingProvider
    from rag_pipeline.embeddings import SentenceTransformerEmbeddingProvider
    from rag_pipeline.hybrid_retriever import HybridRetriever
    from rag_pipeline.models import EmbeddingMetadata, RetrievalResult

    from core.embeddings import EmbeddingInfo, EmbeddingProviderProtocol
    from core.retrieval import RetrievedResult, RetrieverProtocol

    def _embedding_providers_fit(
        provider: SentenceTransformerEmbeddingProvider,
        cached: CachingEmbeddingProvider,
        metadata: EmbeddingMetadata,
    ) -> None:
        _provider: EmbeddingProviderProtocol = provider
        _cached: EmbeddingProviderProtocol = cached
        _info: EmbeddingInfo = metadata

    def _retrieval_fits(retriever: HybridRetriever, result: RetrievalResult) -> None:
        _retriever: RetrieverProtocol = retriever
        _result: RetrievedResult = result
