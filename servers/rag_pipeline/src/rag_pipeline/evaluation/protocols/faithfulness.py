"""
FaithfulnessBackend: the judge FaithfulnessMetric delegates to.

Faithfulness needs an LLM judge, which is not rag_pipeline's to own: the
backend keeps answer judging (agentic/evaluation/judging/: the
hand-rolled judge and the ragas-backed one, selected by
wiring.factories.evaluation.build_faithfulness_backend) and passes one in.
Its own FaithfulnessBackend protocol has the same shape, so either side's
implementation satisfies both.
"""

from __future__ import annotations

from typing import Protocol


class FaithfulnessBackend(Protocol):
    """Capability contract: score how grounded an answer is in its context."""

    async def evaluate(
        self,
        *,
        query: str,
        answer: str,
        contexts: list[str],
    ) -> float | None:
        """
        Return a faithfulness score in [0.0, 1.0], or None if
        evaluation was not possible (e.g. a malformed judge response).
        """
        ...
