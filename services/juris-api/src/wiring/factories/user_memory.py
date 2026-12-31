"""
User memory write-path composition.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from adapters.persistence.sqlalchemy.session import session_factory
from agentic.guardrails.pii import PresidioPIIDetector
from application.services.memory_content_guard import MemoryContentGuard
from application.services.user_memory_extraction import (
    MemoryExtractionScheduler,
    UserMemoryExtractor,
)
from core.runtime_config import current_runtime_config
from wiring.factories.retention import create_compliance_hasher

if TYPE_CHECKING:
    from agentic.guardrails.schemas import PIIDetection
    from config.settings import Settings
    from wiring.containers import ClientContainer


class LazyPresidioPIIDetector:
    """
    A PresidioPIIDetector built on first use.

    PresidioPIIDetector loads a spaCy model at construction. Memory
    extraction is rare and runs in the background, so paying that cost
    at startup (in addition to the output guardrail's own detector)
    would slow every boot for a feature most requests never reach.
    Built at most once, under a lock: ``review`` is called from worker
    threads (see MemoryContentGuard.check).
    """

    def __init__(
        self,
        *,
        spacy_model: str,
    ) -> None:
        self._spacy_model = spacy_model
        self._detector: PresidioPIIDetector | None = None
        self._lock = threading.Lock()

    def review(
        self,
        *,
        text: str,
        evidence_text: str,
    ) -> tuple[str, tuple[PIIDetection, ...]]:
        if self._detector is None:
            with self._lock:
                if self._detector is None:
                    self._detector = PresidioPIIDetector(
                        spacy_model=self._spacy_model,
                    )

        return self._detector.review(
            text=text,
            evidence_text=evidence_text,
        )


def rag_enabled() -> bool:
    """rag.enabled from the runtime settings: memory needs embeddings."""

    return current_runtime_config().rag_enabled


def create_memory_content_guard(
    *,
    settings: Settings,
) -> MemoryContentGuard:
    """
    Build the process-wide memory content guard.

    Called once from main.py's lifespan: the same instance screens what
    extraction proposes and what a user types in (``POST``/``PATCH
    /memory/items``, read from ``app.state``), so Presidio's spaCy model is
    loaded at most once, on first use.
    """

    return MemoryContentGuard(
        pii_detector=LazyPresidioPIIDetector(
            spacy_model=settings.guardrails.GUARDRAIL_SPACY_MODEL,
        ),
    )


def create_memory_extraction_scheduler(
    *,
    settings: Settings,
    clients: ClientContainer,
    guard: MemoryContentGuard | None = None,
) -> MemoryExtractionScheduler:
    """
    Build the process-wide scheduler for user-memory extraction.

    Called once from main.py's lifespan and read from ``app.state``,
    never constructed per request: it owns the set of in-flight
    background runs (at most one per conversation), which only means
    something if there is exactly one of it. Shares the orchestrator's
    embedding provider and LLM resolver rather than loading its own, and
    the API's content guard when given one.
    """

    return MemoryExtractionScheduler(
        extractor=UserMemoryExtractor(
            session_factory=session_factory,
            embedding_provider=clients.embedding_provider,
            llm_client_factory=clients.llm_resolver.internal,
            rag_available=rag_enabled,
            guard=guard or create_memory_content_guard(settings=settings),
            compliance_hasher=create_compliance_hasher(),
        ),
    )
