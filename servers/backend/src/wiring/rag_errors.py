"""
rag_pipeline errors -> backend AppErrors, in one place.

rag_pipeline raises its own hierarchy (rag_pipeline.errors). The app
reaches the pipeline through two objects only, both in
wiring/rag_runtime.py, and they translate here:

- LazyHybridRetriever.retrieve() (the retriever tool's retriever):
  RetrievalUnavailableError -> core RetrievalUnavailableError, which
  RetrieverTool turns into its non-evidence "unavailable" result; any
  other pipeline RAGError -> the same-named core class.
- SwitchableEmbeddingProvider.embed()/embed_one() (answer-gate
  similarity, user memory): EmbeddingError -> core EmbeddingError.

Each translated error keeps its message and the class's status_code /
error_code from core/exceptions/rag.py, exactly what the same error
carried when rag was part of the backend; the pipeline error stays
attached as __cause__.

The other direction: the backend's RAGIndexPersistenceService raises core
RAGError inside PgVectorStore.upsert(); IndexPersistenceErrors (below)
turns it into the pipeline's RAGError there, so the pipeline's own
handling (log "PGVector upsert failed", re-raise) is unchanged.

Ingestion (offline: wiring/cli/ingest_offline.py and the application
services it builds) has no HTTP surface; those callers handle the
pipeline's IngestionError/RAGError directly.

Imported only on the RAG path (never with RAG_ENABLED=false).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from rag_pipeline import errors as pipeline_errors

from core.exceptions import rag as backend_errors

if TYPE_CHECKING:
    from rag_pipeline.models import Chunk
    from rag_pipeline.protocols.index_persistence import RAGIndexPersistenceProtocol

# Most specific first.
_TO_BACKEND: tuple[tuple[type[pipeline_errors.RAGError], type[backend_errors.RAGError]], ...] = (
    (pipeline_errors.RetrievalUnavailableError, backend_errors.RetrievalUnavailableError),
    (pipeline_errors.EmbeddingError, backend_errors.EmbeddingError),
    (pipeline_errors.RerankError, backend_errors.RerankError),
    (pipeline_errors.VectorStoreError, backend_errors.VectorStoreError),
    (pipeline_errors.RAGError, backend_errors.RAGError),
)


def to_backend_error(error: pipeline_errors.RAGError) -> backend_errors.RAGError:
    """The core/exceptions/rag.py error for a pipeline RAGError, same message."""

    for pipeline_type, backend_type in _TO_BACKEND:
        if isinstance(error, pipeline_type):
            return backend_type(message=error.message)
    raise TypeError(f"not a rag_pipeline RAGError: {type(error).__name__}")  # pragma: no cover


@contextmanager
def backend_rag_errors() -> Iterator[None]:
    """Re-raise a pipeline RAGError from the block as its backend AppError."""

    try:
        yield
    except pipeline_errors.RAGError as error:
        raise to_backend_error(error) from error


class IndexPersistenceErrors:
    """
    RAGIndexPersistenceProtocol around the backend's
    RAGIndexPersistenceService: a core RAGError it raises reaches
    PgVectorStore as the pipeline's RAGError (same message).
    """

    def __init__(self, service: RAGIndexPersistenceProtocol) -> None:
        self._service = service

    async def persist(
        self,
        *,
        chunks: list[Chunk],
        vectors: list[list[float]],
        embedding_model: str,
        embedding_dimension: int,
    ) -> None:
        try:
            await self._service.persist(
                chunks=chunks,
                vectors=vectors,
                embedding_model=embedding_model,
                embedding_dimension=embedding_dimension,
            )
        except backend_errors.RAGError as error:
            raise pipeline_errors.RAGError(error.message) from error
