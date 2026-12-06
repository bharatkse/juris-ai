"""
Content security exceptions (core/security/content_sanitizer.py).
"""

from __future__ import annotations

from core.exceptions.base import AppError


class SanitizationError(AppError):
    """
    Content sanitization failed unexpectedly (not a detected threat: those
    are findings in the SanitizationResult). Keeps AppError's status and
    code (500, ERROR_INTERNAL_SERVER_ERROR), exactly what it carried when
    it was RAG ingestion's SanitizationError, before the sanitizer moved
    here from rag/ingestion/sanitizer.py. RAG ingestion gets it as
    rag_pipeline's own SanitizationError (wiring/rag_errors.py).
    """
