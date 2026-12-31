"""
E2E: the app loads the RAG models itself. The other tests share one loaded copy
(shared_models.py), so without these a broken real load would go unnoticed.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from juris_rag import embeddings

from main import app as fastapi_app
from tests.e2e.shared_models import SharedModels

pytestmark = pytest.mark.requires_rag


def _models() -> dict[str, object]:
    pipeline = fastapi_app.state.rag_runtime.pipeline
    embedding = pipeline.embedding_provider._wrapped
    return {"embedding": embedding._model, "reranker": pipeline.hybrid_retriever._reranker._model}


@pytest.mark.real_model_loading
async def test_the_app_loads_both_models_at_startup(
    e2e_client: AsyncClient, shared_models: SharedModels
) -> None:
    await fastapi_app.state.rag_runtime.warm_up()

    models = _models()
    assert None not in models.values()
    assert len(shared_models.real_loads) == 2
    assert not {id(model) for model in models.values()} & shared_models.shared_ids()
    vector = await fastapi_app.state.embedding_provider.embed_one(text="a clause of a lease")
    assert len(vector) == embeddings.DEFAULT_EMBEDDING_DIMENSION


async def test_the_other_tests_share_the_models_but_not_the_app(
    e2e_client: AsyncClient, shared_models: SharedModels
) -> None:
    await fastapi_app.state.rag_runtime.warm_up()

    assert shared_models.real_loads == []
    assert {id(model) for model in _models().values()} == shared_models.shared_ids()
