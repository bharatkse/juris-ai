"""
Feature markers and the preexisting-only quarantine (tests/quarantine.py).
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from tests.quarantine import (
    PREEXISTING,
    REGISTRY_PATH,
    REQUIRES_RAG,
    REQUIRES_REMOTE_ROUTING,
    FeatureFlags,
    QuarantineEntry,
    apply_skips,
    load_registry,
    summary_line,
)

NORMAL = FeatureFlags()
RAG_OFF = FeatureFlags(rag_enabled=False)
LOCAL = FeatureFlags(local_routing=True)


class _Item:
    def __init__(self, nodeid: str, *markers: str) -> None:
        self.nodeid = nodeid
        self._markers = markers
        self.added: list[pytest.MarkDecorator] = []

    def iter_markers(self, name: str | None = None):
        return iter([m for m in self._markers if name is None or m == name])

    def add_marker(self, marker: pytest.MarkDecorator) -> None:
        self.added.append(marker)

    @property
    def skip_reason(self) -> str | None:
        return next((m.kwargs["reason"] for m in self.added if m.name == "skip"), None)


def _entry(pattern: str, expires: date = date(2099, 1, 1)) -> QuarantineEntry:
    return QuarantineEntry(pattern=pattern, reason="r", added=date(2026, 12, 5), expires=expires)


@pytest.mark.parametrize(
    ("flags", "rag_skipped", "routing_skipped"),
    [(NORMAL, False, False), (RAG_OFF, True, False), (LOCAL, False, True)],
)
def test_markers_skip_only_in_the_mode_they_need(
    flags: FeatureFlags, rag_skipped: bool, routing_skipped: bool
) -> None:
    rag = _Item("tests/e2e/test_a.py::test_rag", REQUIRES_RAG)
    routing = _Item("tests/e2e/test_a.py::test_failover", REQUIRES_REMOTE_ROUTING)
    plain = _Item("tests/e2e/test_a.py::test_plain")

    apply_skips([rag, routing, plain], [], flags=flags)

    assert (rag.skip_reason is not None) is rag_skipped
    assert (routing.skip_reason is not None) is routing_skipped
    assert plain.skip_reason is None
    if rag_skipped:
        assert rag.skip_reason == "requires RAG_ENABLED=true"
    if routing_skipped:
        assert routing.skip_reason == "requires ROUTING_LLM_PROVIDER=default"


def test_preexisting_entries_are_skipped_in_every_mode() -> None:
    for flags in (NORMAL, RAG_OFF, LOCAL):
        item = _Item("tests/smoke/test_old.py::test_broken")
        counts = apply_skips([item], [_entry("tests/smoke/test_old.py::*")], flags=flags)
        assert counts == Counter({PREEXISTING: 1})
        assert item.skip_reason.startswith("quarantined until 2099-01-01")


def test_an_expired_entry_fails_the_run(tmp_path: Path) -> None:
    registry = tmp_path / "quarantine.yaml"
    registry.write_text(
        "quarantine:\n  - test: tests/x.py\n    reason: r\n    category: preexisting\n"
        "    added: 2026-12-01\n    expires: 2026-12-04\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="expired on 2026-12-04"):
        load_registry(registry, today=date(2026, 12, 5))


@pytest.mark.parametrize("category", ["flag:rag_disabled", "flag:local_routing", "flaky"])
def test_only_preexisting_entries_are_allowed(tmp_path: Path, category: str) -> None:
    registry = tmp_path / "quarantine.yaml"
    registry.write_text(
        f"quarantine:\n  - test: tests/x.py\n    reason: r\n    category: {category}\n"
        "    added: 2026-12-05\n    expires: 2027-01-01\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="takes a marker"):
        load_registry(registry)


def test_an_entry_without_an_expiry_fails(tmp_path: Path) -> None:
    registry = tmp_path / "quarantine.yaml"
    registry.write_text(
        "quarantine:\n  - test: tests/x.py\n    reason: r\n    category: preexisting\n"
        "    added: 2026-12-05\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="missing expires"):
        load_registry(registry)


def test_the_summary_names_the_mode_and_counts() -> None:
    line = summary_line(Counter({REQUIRES_RAG: 3, PREEXISTING: 1}), RAG_OFF)

    assert line == (
        "Feature mode RAG_ENABLED=false, ROUTING_LLM_PROVIDER=default: 4 tests skipped "
        "(preexisting=1, requires_rag=3)"
    )


def test_the_checked_in_registry_is_valid_and_preexisting_only() -> None:
    entries = load_registry(REGISTRY_PATH)

    assert len(entries) <= 1
    assert all(entry.expires > entry.added for entry in entries)
