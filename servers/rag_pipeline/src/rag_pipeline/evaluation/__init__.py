"""
Retrieval evaluation (public API, with rag_pipeline itself).

Golden datasets, retrieval metrics (MRR, precision@k, recall@k, and the
judge-backed faithfulness metric through a FaithfulnessBackend port), the
evaluation runner, the per-mode checked retriever used by the nightly
gate, and the quality gate. The backend's composition-root scripts
(servers/backend/scripts/python/evaluate_rag_retrieval.py and friends)
run them against the real stores.
"""

from rag_pipeline.evaluation.datasets.golden_dataset import GoldenDataset
from rag_pipeline.evaluation.datasets.loader import GoldenDatasetLoader
from rag_pipeline.evaluation.metrics.base import RAGMetric
from rag_pipeline.evaluation.metrics.faithfulness import FaithfulnessMetric
from rag_pipeline.evaluation.metrics.mrr import MeanReciprocalRank
from rag_pipeline.evaluation.metrics.precision import PrecisionAtK
from rag_pipeline.evaluation.metrics.recall import RecallAtK
from rag_pipeline.evaluation.metrics.text_matching import evidence_in_text, normalize_for_matching
from rag_pipeline.evaluation.models import (
    EvaluationCase,
    EvaluationResult,
    MetricResult,
    RetrievalEvaluationReport,
)
from rag_pipeline.evaluation.models.quality_gate import (
    QualityGateResult,
    RetrievalQualityGate,
)
from rag_pipeline.evaluation.protocols.faithfulness import FaithfulnessBackend
from rag_pipeline.evaluation.retrieval_evaluator import RetrievalEvaluator
from rag_pipeline.evaluation.retrieval_mode import (
    EVAL_MODES,
    ModeCheckedRetriever,
    RetrievalModeError,
    format_step_summary,
    latency_percentile,
)
from rag_pipeline.evaluation.retrieval_runner import RetrievalEvaluationRunner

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
