"""
Global pytest configuration. Settings isolation is in the top-level
conftest (services/juris-api/conftest.py), which runs first.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

from adapters.persistence.sqlalchemy.session import admin_engine, engine
from config.features import FeatureSettings
from tests.db_guard import install_destructive_sql_guard
from tests.quarantine import (
    REQUIRES_RAG,
    FeatureFlags,
    apply_skips,
    load_registry,
    summary_line,
)

_SKIP_COUNTS = pytest.StashKey[Counter[str]]()
_FLAGS = pytest.StashKey[FeatureFlags]()


def _feature_flags() -> FeatureFlags:
    # The same bootstrap settings the app reads (environment, then
    # services/juris-api/.env). CI runs the suite once with RAG_ENABLED=false.
    features = FeatureSettings()
    return FeatureFlags(rag_enabled=features.RAG_ENABLED, local_routing=features.local_routing)


def pytest_configure(config: pytest.Config) -> None:
    # Destructive SQL through the app's engines only on a disposable
    # database (tests/db_guard.py; docs/debug/2026-12-07-compliance-log-
    # data-loss.md).
    install_destructive_sql_guard(engine)
    install_destructive_sql_guard(admin_engine)

    config.addinivalue_line(
        "markers",
        "requires_rag: needs RAG; skipped while RAG_ENABLED=false (tests/quarantine.py)",
    )
    config.addinivalue_line(
        "markers",
        "requires_remote_routing: needs the remote planner failover; skipped while "
        "ROUTING_LLM_PROVIDER=local (tests/quarantine.py)",
    )
    config.addinivalue_line(
        "markers",
        "timing: asserts wall-clock bounds; run alone on an idle machine "
        "(make test-timing), deselected from make test-e2e",
    )
    config.addinivalue_line(
        "markers",
        "real_model_loading: loads the RAG models as the app does, instead of sharing "
        "one copy (tests/e2e/shared_models.py)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Feature markers and the preexisting-only quarantine (tests/quarantine.py).
    flags = _feature_flags()
    config.stash[_FLAGS] = flags
    config.stash[_SKIP_COUNTS] = apply_skips(items, load_registry(), flags=flags)

    for item in items:
        path = str(item.path)

        if "/tests/unit/" in path:
            item.add_marker(pytest.mark.unit)

        elif "/tests/smoke/" in path:
            item.add_marker(pytest.mark.smoke)

        elif "/tests/e2e/" in path:
            item.add_marker(pytest.mark.e2e)


@pytest.fixture(autouse=True)
def disable_langsmith(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Disable LangSmith tracing during unit tests.
    """

    monkeypatch.setenv(
        "LANGSMITH_TRACING",
        "false",
    )
    monkeypatch.setenv(
        "LANGSMITH_TRACING_V2",
        "false",
    )


# def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
#     try:
#         import ragas._analytics as analytics

#         batcher = analytics._analytics_batcher
#         batcher.shutdown()
#     except ImportError:
#         pass


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    """Make feature-mode skips visible at the end of every run."""

    if _FLAGS not in config.stash:
        return
    terminalreporter.write_line(summary_line(config.stash[_SKIP_COUNTS], config.stash[_FLAGS]))


@pytest.fixture(autouse=True)
def no_rag_calls_when_rag_is_off(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    With RAG off, an e2e or smoke test not marked requires_rag must make no
    retrieval, embedding or reranker call: each one raises. This enforces
    "RAG_ENABLED=false means no RAG calls" on every run in that mode.
    """

    path = str(request.node.path)
    if "/tests/e2e/" not in path and "/tests/smoke/" not in path:
        return
    if _feature_flags().rag_enabled or request.node.get_closest_marker(REQUIRES_RAG):
        return

    from juris_rag import (
        CrossEncoderReranker,
        HybridRetriever,
        SentenceTransformerEmbeddingProvider,
    )

    from agentic.tools.retrieval import RetrieverTool

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            f"RAG code path called with RAG_ENABLED=false in {request.node.nodeid}; "
            "mark the test requires_rag or fix the leak."
        )

    async def forbidden_async(*args: Any, **kwargs: Any) -> Any:
        forbidden(*args, **kwargs)

    monkeypatch.setattr(HybridRetriever, "retrieve", forbidden_async)
    monkeypatch.setattr(RetrieverTool, "execute", forbidden_async)
    monkeypatch.setattr(SentenceTransformerEmbeddingProvider, "__init__", forbidden)
    monkeypatch.setattr(SentenceTransformerEmbeddingProvider, "embed", forbidden_async)
    monkeypatch.setattr(CrossEncoderReranker, "__init__", forbidden)
    monkeypatch.setattr(CrossEncoderReranker, "rerank", forbidden_async)
