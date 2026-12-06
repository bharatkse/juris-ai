"""
The backend's embedding contract.

Embeddings are used beyond RAG retrieval -- the answer gate's similarity
check (agentic/evaluation/similarity.py) and user memory -- so the
backend owns the contract its code depends on, instead of taking it from
the rag_pipeline package (which RAG_ENABLED=false never imports). Its
embedding providers satisfy it structurally (tests/unit/wiring/
test_rag_contracts.py).

The default model and dimension are the backend's configuration:
wiring/factories/rag.py passes them to rag_pipeline's
SentenceTransformerEmbeddingProvider, and the switchable provider
(wiring/rag_runtime.py) reports them before the pipeline is built.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# BAAI/bge-small-en-v1.5, 384 dimensions. Must equal rag_pipeline's own
# defaults (rag_pipeline.embeddings.DEFAULT_EMBEDDING_*): the stored
# vectors and their model name are what retrieval filters on.
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_EMBEDDING_DIMENSION = 384


class EmbeddingInfo(Protocol):
    """Which model produced a provider's vectors, and their dimension."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...


@dataclass(frozen=True, slots=True)
class EmbeddingMetadata:
    """The backend's EmbeddingInfo value."""

    model_name: str
    dimension: int


class EmbeddingProviderProtocol(Protocol):
    """Provider-independent embedding capability."""

    @property
    def metadata(self) -> EmbeddingInfo:
        """Return metadata describing the embedding representation."""
        ...

    async def embed(
        self,
        *,
        texts: list[str],
    ) -> list[list[float]]:
        """
        Generate embeddings for multiple texts.

        Returned vectors must preserve input order.
        """
        ...

    async def embed_one(
        self,
        *,
        text: str,
    ) -> list[float]:
        """Generate an embedding for a single query."""
        ...
