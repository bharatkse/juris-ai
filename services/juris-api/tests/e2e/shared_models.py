"""
One copy of the RAG models for the whole e2e run.

Every test starts the app, and every start loads the embedding model and the
reranker again. Only the loaded weights are shared here: each test still builds its
own app, pipeline, providers, settings and database state. A test marked
``real_model_loading`` loads them as the app does (test_model_loading.py).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from juris_rag import embeddings, reranker

_load = embeddings.load_cached_first


class SharedModels:
    def __init__(self) -> None:
        # The app loads models in worker threads, which can outlive their test.
        self._lock = threading.Lock()
        self._models: dict[str, Any] = {}
        self._real = False
        self.real_loads: list[str] = []

    def load(self, load: Callable[..., Any], *, model_name: str) -> Any:
        """Stands in for juris_rag's load_cached_first(). A failed load isn't kept."""

        if self._real:
            model = _load(load, model_name=model_name)
            self.real_loads.append(model_name)
            return model
        with self._lock:
            if model_name not in self._models:
                self._models[model_name] = _load(load, model_name=model_name)
            return self._models[model_name]

    def shared_ids(self) -> set[int]:
        with self._lock:
            return {id(model) for model in self._models.values()}

    @contextmanager
    def real_loading(self) -> Iterator[None]:
        self._real, self.real_loads = True, []
        try:
            yield
        finally:
            self._real, self.real_loads = False, []


@pytest.fixture(scope="session")
def _shared_models_for_the_run() -> Iterator[SharedModels]:
    shared = SharedModels()
    with pytest.MonkeyPatch.context() as patch:
        for module in (embeddings, reranker):
            patch.setattr(module, "load_cached_first", shared.load)
        yield shared


@pytest.fixture(autouse=True)
def shared_models(
    request: pytest.FixtureRequest, _shared_models_for_the_run: SharedModels
) -> Iterator[SharedModels]:
    if request.node.get_closest_marker("real_model_loading") is None:
        yield _shared_models_for_the_run
        return
    with _shared_models_for_the_run.real_loading():
        yield _shared_models_for_the_run
