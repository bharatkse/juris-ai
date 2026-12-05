"""
RAG pipeline exceptions.
"""

from __future__ import annotations

from core.constants import (
    ERROR_RAG_DISABLED,
    ERROR_RAG_UNAVAILABLE,
    HTTP_409_CONFLICT,
    HTTP_503_SERVICE_UNAVAILABLE,
)
from core.exceptions.base import AppError


class RAGError(AppError):
    """Base exception for RAG pipeline failures."""


class EmbeddingError(RAGError):
    """Embedding model failed to load or produce vectors."""


class VectorStoreError(RAGError):
    """Vector store read/write failed."""


class RetrievalUnavailableError(RAGError):
    """
    No search could run: the stores failed, or two components failed at
    once (see HybridRetriever.retrieve()). One failed component degrades
    the search instead of raising this.
    """


class RerankError(RAGError):
    """Reranking model failed."""


class SimilarityUnavailableError(RAGError):
    """
    The answer gate's embedding similarity couldn't be computed: the
    embedding model failed or took too long (review G2). The gate then
    gives the "couldn't verify" answer instead of scoring the answer.
    """


class RagDisabledError(RAGError):
    """
    The deployment runs without RAG (RAG_ENABLED=false,
    config/features.py), and the request needs it: a feature that depends
    on the indexed library or on embeddings (turning on user memory).
    409, not 503: it is the deployment's configuration, so retrying won't
    help. Also raised by the switchable embedding provider
    (wiring/rag_runtime.py)
    should anything still ask for embeddings.
    """

    status_code = HTTP_409_CONFLICT
    error_code = ERROR_RAG_DISABLED
    default_message = "Document search isn't enabled in this deployment."
    expose_message = True


class RagUnavailableError(RAGError):
    """
    RAG is enabled but its models couldn't be loaded (the lazy build after
    rag.enabled was switched on, wiring/rag_runtime.py). The setting stays
    on; the next request tries the build again.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = ERROR_RAG_UNAVAILABLE
    default_message = "Document search is enabled but its models could not be loaded."
    expose_message = True
