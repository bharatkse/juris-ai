"""
RAG capability protocols.
"""

from rag_pipeline.protocols.embedding_provider import EmbeddingProviderProtocol
from rag_pipeline.protocols.keyword import KeywordStoreProtocol
from rag_pipeline.protocols.vector import VectorStoreProtocol

__all__ = [
    "EmbeddingProviderProtocol",
    "KeywordStoreProtocol",
    "VectorStoreProtocol",
]
