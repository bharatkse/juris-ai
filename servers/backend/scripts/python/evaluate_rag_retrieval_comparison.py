import asyncio
from pathlib import Path

from rag_pipeline.embeddings import SentenceTransformerEmbeddingProvider
from rag_pipeline.evaluation.datasets.loader import GoldenDatasetLoader
from rag_pipeline.evaluation.metrics.faithfulness import FaithfulnessMetric
from rag_pipeline.evaluation.metrics.mrr import MeanReciprocalRank
from rag_pipeline.evaluation.metrics.precision import PrecisionAtK
from rag_pipeline.evaluation.metrics.recall import RecallAtK
from rag_pipeline.evaluation.retrieval_evaluator import RetrievalEvaluator
from rag_pipeline.evaluation.retrieval_runner import RetrievalEvaluationRunner
from rag_pipeline.keyword_store import PostgresKeywordStore
from rag_pipeline.models import RetrievalResult
from rag_pipeline.pgvector_store import PgVectorStore

from adapters.cache.base import AbstractCache
from config.settings import Settings
from wiring.factories.cache import build_cache
from wiring.factories.evaluation import build_faithfulness_backend
from wiring.factories.rag import build_keyword_store, build_rag_pipeline, build_vector_store

# The golden datasets live with the RAG package (servers/rag_pipeline/tests/datasets/).
DATASET_PATH = (
    Path(__file__).resolve().parents[3]
    / "rag_pipeline"
    / "tests"
    / "datasets"
    / "rag"
    / "evaluation"
    / "legal_retrieval_gold_v1.json"
)
TOP_K = 5


class VectorRetriever:
    def __init__(
        self,
        *,
        vector_store: PgVectorStore,
        embedding_provider: SentenceTransformerEmbeddingProvider,
    ) -> None:
        self._vector_store = vector_store
        self._embedding_provider = embedding_provider

    async def retrieve(
        self,
        *,
        query: str,
        top_k: int,
    ) -> list[RetrievalResult]:
        vector = await self._embedding_provider.embed_one(text=query)

        return await self._vector_store.query(
            vector=vector,
            top_k=top_k,
            embedding_model=self._embedding_provider.metadata.model_name,
        )


class KeywordRetriever:
    def __init__(
        self,
        *,
        keyword_store: PostgresKeywordStore,
    ) -> None:
        self._keyword_store = keyword_store

    async def retrieve(
        self,
        *,
        query: str,
        top_k: int,
    ) -> list[RetrievalResult]:
        return await self._keyword_store.query(
            query=query,
            top_k=top_k,
        )


def build_evaluator(*, settings: Settings, cache: AbstractCache) -> RetrievalEvaluator:
    return RetrievalEvaluator(
        metrics=[
            RecallAtK(k=TOP_K),
            PrecisionAtK(k=TOP_K),
            MeanReciprocalRank(),
            # NOTE: the golden dataset has no populated `answer` field
            # for any case today, so this always reports "no generated
            # answer" with passed=True (not applicable, not a failure --
            # see faithfulness.py) until the dataset (or this script)
            # produces real answers. score stays 0.0 and is visible in
            # mean_scores, but it does NOT drag down passed_cases/
            # pass_rate. Wired in now so it activates automatically
            # once that gap is closed.
            FaithfulnessMetric(backend=build_faithfulness_backend(settings=settings, cache=cache)),
        ],
    )


async def evaluate(
    name: str,
    retriever,
    *,
    settings: Settings,
    cache: AbstractCache,
) -> None:
    dataset = GoldenDatasetLoader().load(
        path=DATASET_PATH,
    )

    runner = RetrievalEvaluationRunner(
        retriever=retriever,
        evaluator=build_evaluator(settings=settings, cache=cache),
        top_k=TOP_K,
    )

    report = await runner.evaluate(
        dataset=dataset,
    )

    print(f"\n=== {name} ===")
    print(f"Cases:        {report.case_count}")
    print(f"Passed:       {report.passed_cases}")
    print(f"Failed:       {report.failed_cases}")
    print(f"Pass rate:    {report.pass_rate:.2%}")

    print("\nMean scores:")
    for metric, score in report.mean_scores.items():
        print(f"  {metric}: {score:.4f}")


async def main() -> None:
    settings = Settings()

    cache = build_cache(settings=settings)

    pipeline = build_rag_pipeline(
        settings=settings,
        cache=cache,
    )

    embedding_provider = SentenceTransformerEmbeddingProvider()

    vector_store = build_vector_store()

    vector_retriever = VectorRetriever(
        vector_store=vector_store,
        embedding_provider=embedding_provider,
    )

    keyword_retriever = KeywordRetriever(
        keyword_store=build_keyword_store(),
    )

    await evaluate(
        "VECTOR",
        vector_retriever,
        settings=settings,
        cache=cache,
    )

    await evaluate(
        "KEYWORD",
        keyword_retriever,
        settings=settings,
        cache=cache,
    )

    await evaluate(
        "HYBRID",
        pipeline.hybrid_retriever,
        settings=settings,
        cache=cache,
    )


if __name__ == "__main__":
    asyncio.run(main())
