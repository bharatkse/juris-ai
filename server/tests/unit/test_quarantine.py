"""
The test quarantine (tests/quarantine.py): skips only while
RUN_QUARANTINED_TESTS is false, whose default is false only while a
temporary debug flag is active, and never edits a test.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from tests.quarantine import (
    LOCAL_ROUTING,
    PREEXISTING,
    RAG_DISABLED,
    REGISTRY_PATH,
    DebugFlags,
    QuarantineEntry,
    apply_quarantine,
    load_registry,
    run_quarantined,
    summary_line,
)

NORMAL = DebugFlags()
DEBUG = DebugFlags(rag_enabled=False, local_routing=True)
RAG_OFF = DebugFlags(rag_enabled=False)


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
    def skipped(self) -> bool:
        return any(marker.name == "skip" for marker in self.added)


def _entry(pattern: str, category: str) -> QuarantineEntry:
    return QuarantineEntry(pattern=pattern, reason="r", category=category, added=date(2026, 12, 4))


@pytest.mark.parametrize(
    ("env", "flags", "expected"),
    [
        ({}, NORMAL, True),
        ({}, DEBUG, False),
        ({}, RAG_OFF, False),
        ({"RUN_QUARANTINED_TESTS": "true"}, DEBUG, True),
        ({"RUN_QUARANTINED_TESTS": "false"}, NORMAL, False),
        ({"RUN_QUARANTINED_TESTS": ""}, NORMAL, True),
    ],
)
def test_run_quarantined_defaults_to_not_in_debug_mode(
    env: dict, flags: DebugFlags, expected: bool
) -> None:
    assert run_quarantined(env, flags) is expected


def test_an_invalid_run_quarantined_value_fails() -> None:
    with pytest.raises(ValueError, match="true or false"):
        run_quarantined({"RUN_QUARANTINED_TESTS": "maybe"}, NORMAL)


def test_with_quarantine_off_nothing_is_skipped() -> None:
    items = [_Item("tests/e2e/test_a.py::test_x", "requires_rag")]

    counts = apply_quarantine(
        items, [_entry("tests/e2e/*", PREEXISTING)], flags=DEBUG, enabled=False
    )

    assert counts == Counter()
    assert not items[0].skipped


def test_registry_entries_skip_only_under_their_flag() -> None:
    entries = [
        _entry("tests/e2e/test_rag.py::*", RAG_DISABLED),
        _entry("tests/e2e/test_route.py::test_failover", LOCAL_ROUTING),
        _entry("tests/smoke/test_old.py::test_broken", PREEXISTING),
    ]
    rag = _Item("tests/e2e/test_rag.py::test_one")
    route = _Item("tests/e2e/test_route.py::test_failover")
    old = _Item("tests/smoke/test_old.py::test_broken")
    other = _Item("tests/e2e/test_other.py::test_fine")

    counts = apply_quarantine([rag, route, old, other], entries, flags=RAG_OFF, enabled=True)

    assert (rag.skipped, route.skipped, old.skipped, other.skipped) == (True, False, True, False)
    assert counts == Counter({RAG_DISABLED: 1, PREEXISTING: 1})
    assert "quarantined [flag:rag_disabled]" in rag.added[0].kwargs["reason"]


def test_markers_skip_while_their_flag_is_active() -> None:
    needs_rag = _Item("tests/e2e/test_a.py::test_rag", "requires_rag")
    needs_remote = _Item("tests/e2e/test_a.py::test_route", "requires_remote_routing")

    apply_quarantine([needs_rag, needs_remote], [], flags=RAG_OFF, enabled=True)

    assert needs_rag.skipped
    assert not needs_remote.skipped


def test_the_summary_line_counts_by_category() -> None:
    assert summary_line(Counter({RAG_DISABLED: 3, PREEXISTING: 1}), enabled=True) == (
        "4 tests quarantined (by category: flag:rag_disabled=3, preexisting=1)"
    )
    assert summary_line(Counter(), enabled=True) == "0 tests quarantined (by category: none)"
    assert summary_line(Counter(), enabled=False).startswith("0 tests quarantined")


def test_a_malformed_registry_fails(tmp_path: Path) -> None:
    registry = tmp_path / "quarantine.yaml"
    registry.write_text(
        "quarantine:\n  - test: tests/x.py\n    category: flaky\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="missing reason, added"):
        load_registry(registry)

    registry.write_text(
        "quarantine:\n  - test: tests/x.py\n    reason: r\n    category: flaky\n"
        "    added: 2026-12-04\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="category 'flaky'"):
        load_registry(registry)


def test_the_checked_in_registry_is_valid() -> None:
    entries = load_registry(REGISTRY_PATH)

    assert all(entry.reason and entry.added for entry in entries)
