"""
rag_pipeline: Juris-AI's retrieval-augmented generation pipeline.

Chunking and ingestion of legal documents, embeddings, the pgvector and
full-text stores, hybrid retrieval (RRF) with cross-encoder reranking,
and retrieval evaluation. Imports nothing from the backend: what it needs
from its host is a port (rag_pipeline.ports), which the backend
implements and injects from its composition root (servers/backend/src/
wiring/).

Public API -- what the backend may import:

- this module (the names below);
- rag_pipeline.errors (the package's error hierarchy);
- rag_pipeline.ports (the ports the host implements);
- rag_pipeline.evaluation (retrieval evaluation: datasets, metrics, gates).

Every other module is internal and may change without notice. Importing
this module loads no model and imports neither torch nor
sentence-transformers: the embedding and reranker models are loaded on
first use.
"""

from rag_pipeline.caching_embedding_provider import CachingEmbeddingProvider
from rag_pipeline.chunk_mapper import ChunkMapper
from rag_pipeline.embeddings import (
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
    SentenceTransformerEmbeddingProvider,
)
from rag_pipeline.hybrid_retriever import HybridRetriever
from rag_pipeline.indexer import RAGIndexer
from rag_pipeline.ingestion.models import DocumentSource, IngestionChunk, ParsedBlock
from rag_pipeline.ingestion.parsers.file import FileParser
from rag_pipeline.ingestion.pipeline import IngestionPipeline
from rag_pipeline.keyword_store import PostgresKeywordStore
from rag_pipeline.models import (
    Chunk,
    EmbeddingMetadata,
    EmbeddingRepresentation,
    IndexedRepresentation,
    RetrievalResult,
)
from rag_pipeline.pgvector_store import PgVectorStore
from rag_pipeline.protocols.document_ingestion import DocumentIngestionProtocol
from rag_pipeline.protocols.embedding_provider import EmbeddingProviderProtocol
from rag_pipeline.protocols.index_persistence import RAGIndexPersistenceProtocol
from rag_pipeline.protocols.indexer import RAGIndexerProtocol
from rag_pipeline.reranker import CrossEncoderReranker

__all__ = [
    "DEFAULT_EMBEDDING_DIMENSION",
    "DEFAULT_EMBEDDING_MODEL",
    "CachingEmbeddingProvider",
    "Chunk",
    "ChunkMapper",
    "CrossEncoderReranker",
    "DocumentIngestionProtocol",
    "DocumentSource",
    "EmbeddingMetadata",
    "EmbeddingProviderProtocol",
    "EmbeddingRepresentation",
    "FileParser",
    "HybridRetriever",
    "IndexedRepresentation",
    "IngestionChunk",
    "IngestionPipeline",
    "ParsedBlock",
    "PgVectorStore",
    "PostgresKeywordStore",
    "RAGIndexPersistenceProtocol",
    "RAGIndexer",
    "RAGIndexerProtocol",
    "RetrievalResult",
    "SentenceTransformerEmbeddingProvider",
]
