"""
Test configuration for servers/rag_pipeline.

The requires_rag marker means what it means in servers/backend
(tests/quarantine.py there): the test is skipped while RAG_ENABLED is
false, so `make test-rag-off` (which also runs these tests) and CI's
RAG-off leg skip it. RAG_ENABLED is read from the environment only; this
package has no settings of its own (its config is passed in by the
backend), so servers/backend/.env is not read here. Unset means on, the
backend's default.
"""

from __future__ import annotations

import os

import pytest

_OFF = {"0", "false", "no", "off"}


def _rag_enabled() -> bool:
    return os.environ.get("RAG_ENABLED", "true").strip().lower() not in _OFF


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if _rag_enabled():
        return
    skip = pytest.mark.skip(reason="requires RAG_ENABLED=true")
    for item in items:
        if item.get_closest_marker("requires_rag") is not None:
            item.add_marker(skip)
