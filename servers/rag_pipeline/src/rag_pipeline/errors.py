"""
Errors rag_pipeline raises on purpose.

The package's own hierarchy, not the backend's: rag_pipeline imports
nothing from the backend. The backend translates these into its own
AppError types (core/exceptions/rag.py, HTTP status and error code
included) in one place, wiring/rag_errors.py, at the objects through
which the app reaches the pipeline (the lazy retriever and the switchable
embedding provider). Class names match the backend's on purpose, so the
mapping is one to one.

    RagPipelineError
    ├── RAGError                     retrieval, indexing, embedding, rerank
    │   ├── EmbeddingError
    │   ├── VectorStoreError
    │   ├── RetrievalUnavailableError
    │   └── RerankError
    └── IngestionError               document ingestion (offline)
        ├── FileReadError
        │   ├── FileDecodeError
        │   └── FileSourceError
        ├── SanitizationError
        ├── ContentValidationError
        └── ChunkingError
"""

from __future__ import annotations


class RagPipelineError(Exception):
    """Base of every error rag_pipeline raises on purpose."""

    # Same default text as the backend's AppError, so an error raised
    # without a message reads the same after translation.
    default_message: str = "An unexpected error occurred."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(message={self.message!r})"


# ---------------------------------------------------------------------------
# Retrieval, indexing, embeddings, reranking
# ---------------------------------------------------------------------------


class RAGError(RagPipelineError):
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


# ---------------------------------------------------------------------------
# Document ingestion
# ---------------------------------------------------------------------------


class IngestionError(RagPipelineError):
    """Base exception for document ingestion failures."""


class FileReadError(IngestionError):
    """Raised when a local file cannot be read or opened."""


class FileDecodeError(FileReadError):
    """Raised when a text file cannot be decoded."""


class FileSourceError(FileReadError):
    """Raised when the file source is invalid."""


class SanitizationError(IngestionError):
    """Raised when document sanitization fails."""


class ContentValidationError(IngestionError):
    """Raised when document content validation fails."""


class ChunkingError(IngestionError):
    """Raised when document content chunk fails."""
