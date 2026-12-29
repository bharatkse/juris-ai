"""
juris_rag: Juris-AI's retrieval-augmented generation pipeline.

Chunking and ingestion of legal documents, embeddings, the pgvector and
full-text stores, hybrid retrieval (RRF) with cross-encoder reranking,
and retrieval evaluation. Imports nothing from the backend: what it needs
from its host is a port (juris_rag.ports), which the backend
implements and injects from its composition root (services/juris-api/src/
wiring/).

Public API -- what the backend may import:

- this module (the names below);
- juris_rag.errors (the package's error hierarchy);
- juris_rag.ports (the ports the host implements);
- juris_rag.evaluation (retrieval evaluation: datasets, metrics, gates).

Every other module is internal and may change without notice. Importing
this module loads no model and imports neither torch nor
sentence-transformers: the embedding and reranker models are loaded on
first use.
"""

from juris_rag.caching_embedding_provider import CachingEmbeddingProvider
from juris_rag.chunk_mapper import ChunkMapper
from juris_rag.embeddings import (
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
    SentenceTransformerEmbeddingProvider,
)
from juris_rag.hybrid_retriever import HybridRetriever
from juris_rag.indexer import RAGIndexer
from juris_rag.ingestion.models import DocumentSource, IngestionChunk, ParsedBlock
from juris_rag.ingestion.parsers.file import FileParser
from juris_rag.ingestion.pipeline import IngestionPipeline
from juris_rag.keyword_store import PostgresKeywordStore
from juris_rag.models import (
    Chunk,
    EmbeddingMetadata,
    EmbeddingRepresentation,
    IndexedRepresentation,
    RetrievalResult,
)
from juris_rag.pgvector_store import PgVectorStore
from juris_rag.protocols.document_ingestion import DocumentIngestionProtocol
from juris_rag.protocols.embedding_provider import EmbeddingProviderProtocol
from juris_rag.protocols.index_persistence import RAGIndexPersistenceProtocol
from juris_rag.protocols.indexer import RAGIndexerProtocol
from juris_rag.reranker import CrossEncoderReranker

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
