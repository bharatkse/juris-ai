"""
Ingestion errors: defined in rag_pipeline.errors (the package's single
error hierarchy) and re-exported here, where the ingestion modules have
always imported them from.
"""

from __future__ import annotations

from rag_pipeline.errors import (
    ChunkingError,
    ContentValidationError,
    FileDecodeError,
    FileReadError,
    FileSourceError,
    IngestionError,
    SanitizationError,
)

__all__ = [
    "ChunkingError",
    "ContentValidationError",
    "FileDecodeError",
    "FileReadError",
    "FileSourceError",
    "IngestionError",
    "SanitizationError",
]
