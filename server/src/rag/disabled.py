"""
Stand-in embedding provider for RAG_ENABLED=false (a temporary debug mode).

No model is loaded. Every embedding call raises RagDisabledError (503,
"Document search is temporarily disabled."), so a feature that needs
embeddings fails with that message instead of hanging or loading a
model: user-memory endpoints, and the answer gate's similarity checks
(which report "unscored", see AnswerQualityPolicy.accept_unscored).
Built only by wiring/factories/clients.py.
"""

from __future__ import annotations

from core.exceptions.rag import RagDisabledError
from rag.models import EmbeddingMetadata

DISABLED_EMBEDDING_MODEL = "disabled"


class DisabledEmbeddingProvider:
    """EmbeddingProviderProtocol that refuses every call."""

    @property
    def metadata(self) -> EmbeddingMetadata:
        return EmbeddingMetadata(model_name=DISABLED_EMBEDDING_MODEL, dimension=0)

    async def embed(self, *, texts: list[str]) -> list[list[float]]:
        raise RagDisabledError()

    async def embed_one(self, *, text: str) -> list[float]:
        raise RagDisabledError()
