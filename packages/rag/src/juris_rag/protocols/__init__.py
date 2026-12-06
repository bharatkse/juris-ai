"""
RAG capability protocols.
"""

from juris_rag.protocols.embedding_provider import EmbeddingProviderProtocol
from juris_rag.protocols.keyword import KeywordStoreProtocol
from juris_rag.protocols.vector import VectorStoreProtocol

__all__ = [
    "EmbeddingProviderProtocol",
    "KeywordStoreProtocol",
    "VectorStoreProtocol",
]
