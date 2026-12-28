"""
Retrieval evaluation (public API, with juris_rag itself).

Golden datasets, retrieval metrics (MRR, precision@k, recall@k, and the
judge-backed faithfulness metric through a FaithfulnessBackend port), the
evaluation runner, the per-mode checked retriever used by the nightly
gate, and the quality gate. The backend's composition-root scripts
(services/juris-api/scripts/python/evaluate_rag_retrieval.py and friends)
run them against the real stores.
"""

from juris_rag.evaluation.datasets.golden_dataset import GoldenDataset
from juris_rag.evaluation.datasets.loader import GoldenDatasetLoader
from juris_rag.evaluation.metrics.base import RAGMetric
from juris_rag.evaluation.metrics.faithfulness import FaithfulnessMetric
from juris_rag.evaluation.metrics.mrr import MeanReciprocalRank
from juris_rag.evaluation.metrics.precision import PrecisionAtK
from juris_rag.evaluation.metrics.recall import RecallAtK
from juris_rag.evaluation.metrics.text_matching import evidence_in_text, normalize_for_matching
from juris_rag.evaluation.models import (
    EvaluationCase,
    EvaluationResult,
    MetricResult,
    RetrievalEvaluationReport,
)
from juris_rag.evaluation.models.quality_gate import (
    QualityGateResult,
    RetrievalQualityGate,
)
from juris_rag.evaluation.protocols.faithfulness import FaithfulnessBackend
from juris_rag.evaluation.retrieval_evaluator import RetrievalEvaluator
from juris_rag.evaluation.retrieval_mode import (
    EVAL_MODES,
    ModeCheckedRetriever,
    RetrievalModeError,
    format_step_summary,
    latency_percentile,
)
from juris_rag.evaluation.retrieval_runner import RetrievalEvaluationRunner

__all__ = [
    "EVAL_MODES",
    "EvaluationCase",
    "EvaluationResult",
    "FaithfulnessBackend",
    "FaithfulnessMetric",
    "GoldenDataset",
    "GoldenDatasetLoader",
    "MeanReciprocalRank",
    "MetricResult",
    "ModeCheckedRetriever",
    "PrecisionAtK",
    "QualityGateResult",
    "RAGMetric",
    "RecallAtK",
    "RetrievalEvaluationReport",
    "RetrievalEvaluationRunner",
    "RetrievalEvaluator",
    "RetrievalModeError",
    "RetrievalQualityGate",
    "evidence_in_text",
    "format_step_summary",
    "latency_percentile",
    "normalize_for_matching",
]
