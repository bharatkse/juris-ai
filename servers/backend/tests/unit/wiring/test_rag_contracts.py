"""
Unit tests: rag_pipeline fits the backend's own contracts.

The backend owns the embedding and retrieval contracts its code depends on
(core/embeddings.py, core/retrieval.py) and the default embedding model
and dimension, which wiring passes into rag_pipeline. These pin the
defaults to rag_pipeline's own and check, at runtime, that rag_pipeline's
objects have what the contracts require (wiring/rag_contracts.py checks
the same statically).
"""

from __future__ import annotations

import inspect

from rag_pipeline import embeddings as pipeline_embeddings
from rag_pipeline.caching_embedding_provider import CachingEmbeddingProvider
from rag_pipeline.embeddings import SentenceTransformerEmbeddingProvider
from rag_pipeline.hybrid_retriever import HybridRetriever
from rag_pipeline.models import Chunk, EmbeddingMetadata, RetrievalResult

from core import embeddings as backend_embeddings
from core.embeddings import EmbeddingProviderProtocol
from core.retrieval import RetrievedChunk, RetrievedResult, RetrieverProtocol


def _members(protocol: type) -> set[str]:
    return {
        name
        for name in vars(protocol)
        if not name.startswith("_") and name not in {"__annotations__"}
    }


def test_the_default_embedding_model_and_dimension_are_rag_pipelines() -> None:
    assert backend_embeddings.DEFAULT_EMBEDDING_MODEL == pipeline_embeddings.DEFAULT_EMBEDDING_MODEL
    assert (
        backend_embeddings.DEFAULT_EMBEDDING_DIMENSION
        == pipeline_embeddings.DEFAULT_EMBEDDING_DIMENSION
    )


def test_rag_pipelines_embedding_providers_fit_the_backend_contract() -> None:
    required = _members(EmbeddingProviderProtocol)
    assert required == {"metadata", "embed", "embed_one"}

    for provider_type in (SentenceTransformerEmbeddingProvider, CachingEmbeddingProvider):
        for name in required:
            assert hasattr(provider_type, name), (provider_type, name)
        for name in ("embed", "embed_one"):
            assert inspect.iscoroutinefunction(getattr(provider_type, name))

    provider = SentenceTransformerEmbeddingProvider(
        model_name=backend_embeddings.DEFAULT_EMBEDDING_MODEL,
        dimension=backend_embeddings.DEFAULT_EMBEDDING_DIMENSION,
    )
    assert provider.metadata == EmbeddingMetadata(
        model_name=backend_embeddings.DEFAULT_EMBEDDING_MODEL,
        dimension=backend_embeddings.DEFAULT_EMBEDDING_DIMENSION,
    )


def test_rag_pipelines_retrieval_results_fit_the_tools_contract() -> None:
    assert inspect.iscoroutinefunction(HybridRetriever.retrieve)
    assert _members(RetrieverProtocol) == {"retrieve"}

    result = RetrievalResult(
        chunk=Chunk(id="c1", text="Section 66.", metadata={"title": "IT Act"}, source="act"),
        score=0.8,
    )
    for name in _members(RetrievedResult):
        assert hasattr(result, name), name
    for name in _members(RetrievedChunk):
        assert hasattr(result.chunk, name), name
