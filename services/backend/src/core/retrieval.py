"""
The backend's retrieval contract: what the retriever tool reads.

RetrieverTool (agentic/tools/retrieval.py) is backend code; it reaches
rag_pipeline's HybridRetriever only through wiring's LazyHybridRetriever,
and reads each result through these structural protocols, which
rag_pipeline's RetrievalResult and Chunk satisfy (tests/unit/wiring/
test_rag_contracts.py).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol


class RetrievedChunk(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def text(self) -> str: ...

    @property
    def source(self) -> str | None: ...

    @property
    def metadata(self) -> Mapping[str, Any]: ...


class RetrievedResult(Protocol):
    @property
    def chunk(self) -> RetrievedChunk: ...

    @property
    def score(self) -> float: ...


class RetrieverProtocol(Protocol):
    async def retrieve(self, *, query: str, top_k: int) -> Sequence[RetrievedResult]: ...
