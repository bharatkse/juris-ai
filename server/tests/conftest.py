"""
Global pytest configuration.
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Any

import pytest

from config.debug import DebugModeSettings
from tests.quarantine import (
    DebugFlags,
    apply_quarantine,
    load_registry,
    run_quarantined,
    summary_line,
)

# ragas (imported transitively by rag.evaluation.faithfulness_backend,
# regardless of which FaithfulnessBackend is actually selected) starts
# a daemon analytics thread at import time and registers an atexit
# handler that flushes it via a real network POST. RAGAS_DO_NOT_TRACK
# is ragas' own sanctioned flag for this (see ragas/_analytics.py).
# This must run at module level, before collection imports any test
# module (and therefore before ragas itself) -- a per-test autouse
# fixture (e.g. via monkeypatch.setenv) runs too late (after
# collection has already imported ragas) and is reverted after each
# test, so it can't reliably cover the final atexit flush at session
# end. setdefault so an explicit override (e.g. deliberately testing
# analytics behavior) isn't clobbered.
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")


_QUARANTINE_COUNTS = pytest.StashKey[Counter[str]]()
_QUARANTINE_ENABLED = pytest.StashKey[bool]()


def _debug_flags() -> DebugFlags:
    # The same settings class the app reads (environment, then server/.env).
    debug = DebugModeSettings()
    return DebugFlags(rag_enabled=debug.RAG_ENABLED, local_routing=debug.local_routing)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "requires_rag: needs RAG; skipped while RAG_ENABLED=false (tests/quarantine.py)",
    )
    config.addinivalue_line(
        "markers",
        "requires_remote_routing: needs the remote planner failover; skipped while "
        "ROUTING_LLM_PROVIDER=local (tests/quarantine.py)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Quarantine (tests/quarantine.py, tests/quarantine.yaml): only while
    # RUN_QUARANTINED_TESTS is false, which is its default only in the
    # temporary debug mode.
    flags = _debug_flags()
    enabled = not run_quarantined(os.environ, flags)
    config.stash[_QUARANTINE_ENABLED] = enabled
    config.stash[_QUARANTINE_COUNTS] = apply_quarantine(
        items,
        load_registry(),
        flags=flags,
        enabled=enabled,
    )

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
    """Make quarantined skips visible at the end of every run."""

    if _QUARANTINE_ENABLED not in config.stash:
        return
    terminalreporter.write_line(
        summary_line(
            config.stash[_QUARANTINE_COUNTS],
            enabled=config.stash[_QUARANTINE_ENABLED],
        )
    )
