"""
Reranker capability contract.

Defines the interface required by the RAG retrieval layer for
second-stage candidate reranking.

Concrete implementations, such as CrossEncoderReranker, implement
this protocol.
"""

from __future__ import annotations

from typing import Protocol

from rag_pipeline.models import RetrievalResult


class RerankerProtocol(Protocol):
    """
    Capability contract for RAG candidate reranking.
    """

    async def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievalResult],
        top_k: int,
        min_relevance: float = 0.0,
    ) -> list[RetrievalResult]:
        """
        Rerank retrieval candidates for the supplied query.

        Args:
            query:
                User retrieval query.

            candidates:
                Candidates produced by vector/keyword retrieval and
                hybrid fusion.

            top_k:
                Maximum number of reranked results to return.
            min_relevance:
                Drop candidates whose model relevance (0-1) is below this.

        Returns:
            Reranked RetrievalResult objects ordered by relevance.
        """

        ...
