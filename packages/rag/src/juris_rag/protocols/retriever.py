"""
What a retrieval tool needs from a retriever (HybridRetriever, or the
wiring's LazyHybridRetriever that builds it on first use).
"""

from __future__ import annotations

from typing import Protocol

from rag_pipeline.models import RetrievalResult


class RetrieverProtocol(Protocol):
    async def retrieve(self, *, query: str, top_k: int) -> list[RetrievalResult]: ...
