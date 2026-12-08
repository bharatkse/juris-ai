"""
Models load from the local cache first; the Hub is asked only on a cache
miss (2026-12-08: a cached model failed to load at startup because DNS
wasn't up yet).
"""

from __future__ import annotations

import pytest

from juris_rag._model_cache import load_cached_first


def test_a_cached_model_loads_without_the_network() -> None:
    calls: list[dict] = []

    def load(**kwargs):
        calls.append(kwargs)
        return "model"

    assert load_cached_first(load, model_name="m") == "model"
    assert calls == [{"local_files_only": True}]


def test_a_cache_miss_falls_back_to_the_hub() -> None:
    calls: list[dict] = []

    def load(**kwargs):
        calls.append(kwargs)
        if kwargs.get("local_files_only"):
            raise OSError("couldn't find them in the cached files")
        return "downloaded"

    assert load_cached_first(load, model_name="m") == "downloaded"
    assert calls == [{"local_files_only": True}, {}]


def test_other_errors_are_not_retried_from_the_hub() -> None:
    def load(**kwargs):
        raise ValueError("bad config")

    with pytest.raises(ValueError):
        load_cached_first(load, model_name="m")


def test_the_reranker_and_embedder_load_cache_first(monkeypatch: pytest.MonkeyPatch) -> None:
    import sentence_transformers

    from juris_rag.embeddings import SentenceTransformerEmbeddingProvider
    from juris_rag.reranker import CrossEncoderReranker

    seen: list[tuple[str, dict]] = []

    class _Fake:
        activation_fn = None

        def __init__(self, name: str, **kwargs) -> None:
            seen.append((name, kwargs))

        def get_embedding_dimension(self) -> int:
            return 384

    monkeypatch.setattr(sentence_transformers, "CrossEncoder", _Fake)
    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", _Fake)

    CrossEncoderReranker(model_name="r")._load()
    SentenceTransformerEmbeddingProvider(model_name="e", dimension=384)._load()

    assert seen == [("r", {"local_files_only": True}), ("e", {"local_files_only": True})]
