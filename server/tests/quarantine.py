"""
Test quarantine for the temporary debug mode (config/debug.py).

Tests are skipped by configuration, never by editing them:

- ``tests/quarantine.yaml`` lists test node IDs or fnmatch patterns, each
  with a reason, a category and the date it was added. A
  ``flag:rag_disabled`` entry is skipped only while RAG_ENABLED=false, a
  ``flag:local_routing`` entry only while ROUTING_LLM_PROVIDER=local, a
  ``preexisting`` entry whenever quarantine is on.
- ``@pytest.mark.requires_rag`` / ``@pytest.mark.requires_remote_routing``
  skip a test while the matching flag is active.

All of it applies only when RUN_QUARANTINED_TESTS is false. Its default is
false while a temporary flag is active and true otherwise, so with the
normal configuration every test runs exactly as before. Wired by
tests/conftest.py, which also prints "N tests quarantined (by category)".
"""

from __future__ import annotations

import fnmatch
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import pytest
import yaml

REGISTRY_PATH = Path(__file__).with_name("quarantine.yaml")

RAG_DISABLED = "flag:rag_disabled"
LOCAL_ROUTING = "flag:local_routing"
PREEXISTING = "preexisting"
CATEGORIES = frozenset({RAG_DISABLED, LOCAL_ROUTING, PREEXISTING})

MARKER_CATEGORIES = {
    "requires_rag": RAG_DISABLED,
    "requires_remote_routing": LOCAL_ROUTING,
}


@dataclass(frozen=True, slots=True)
class DebugFlags:
    rag_enabled: bool = True
    local_routing: bool = False

    @property
    def active(self) -> bool:
        return not self.rag_enabled or self.local_routing


@dataclass(frozen=True, slots=True)
class QuarantineEntry:
    pattern: str
    reason: str
    category: str
    added: date
    owner: str | None = None

    def matches(self, nodeid: str) -> bool:
        return nodeid == self.pattern or fnmatch.fnmatchcase(nodeid, self.pattern)

    def applies(self, flags: DebugFlags) -> bool:
        if self.category == RAG_DISABLED:
            return not flags.rag_enabled
        if self.category == LOCAL_ROUTING:
            return flags.local_routing
        return True


def load_registry(path: Path = REGISTRY_PATH) -> tuple[QuarantineEntry, ...]:
    """The registry's entries; a malformed entry fails the run."""

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    items = raw.get("quarantine") or []
    entries: list[QuarantineEntry] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"{path}: entry {index} is not a mapping.")
        missing = [key for key in ("test", "reason", "category", "added") if not item.get(key)]
        if missing:
            raise ValueError(f"{path}: entry {index} is missing {', '.join(missing)}.")
        if item["category"] not in CATEGORIES:
            raise ValueError(
                f"{path}: entry {index} has category {item['category']!r}; "
                f"expected one of {sorted(CATEGORIES)}."
            )
        added = item["added"]
        entries.append(
            QuarantineEntry(
                pattern=str(item["test"]),
                reason=str(item["reason"]),
                category=str(item["category"]),
                added=added if isinstance(added, date) else date.fromisoformat(str(added)),
                owner=item.get("owner"),
            )
        )
    return tuple(entries)


def run_quarantined(env: Mapping[str, str], flags: DebugFlags) -> bool:
    """RUN_QUARANTINED_TESTS, defaulting to "not in debug mode"."""

    value = env.get("RUN_QUARANTINED_TESTS")
    if value is None or value == "":
        return not flags.active
    lowered = value.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    raise ValueError(f"RUN_QUARANTINED_TESTS must be true or false, got {value!r}.")


class _Item(Protocol):
    nodeid: str

    def iter_markers(self, name: str | None = None) -> Iterable[Any]: ...

    def add_marker(self, marker: Any) -> None: ...


def skip_for(
    item: _Item,
    entries: Iterable[QuarantineEntry],
    flags: DebugFlags,
) -> tuple[str, str] | None:
    """(category, reason) if ``item`` is quarantined under ``flags``."""

    for marker_name, category in MARKER_CATEGORIES.items():
        if any(True for _ in item.iter_markers(name=marker_name)):
            if (category == RAG_DISABLED and not flags.rag_enabled) or (
                category == LOCAL_ROUTING and flags.local_routing
            ):
                return category, f"@pytest.mark.{marker_name} while its flag is active"

    for entry in entries:
        if entry.applies(flags) and entry.matches(item.nodeid):
            return entry.category, entry.reason
    return None


def apply_quarantine(
    items: Iterable[_Item],
    entries: Iterable[QuarantineEntry],
    *,
    flags: DebugFlags,
    enabled: bool,
) -> Counter[str]:
    """Skip quarantined items; the count per category."""

    counts: Counter[str] = Counter()
    if not enabled:
        return counts
    entries = tuple(entries)
    for item in items:
        hit = skip_for(item, entries, flags)
        if hit is None:
            continue
        category, reason = hit
        item.add_marker(pytest.mark.skip(reason=f"quarantined [{category}]: {reason}"))
        counts[category] += 1
    return counts


def summary_line(counts: Counter[str], *, enabled: bool) -> str:
    if not enabled:
        return "0 tests quarantined (RUN_QUARANTINED_TESTS=true: quarantine off)"
    total = sum(counts.values())
    by_category = ", ".join(f"{category}={counts[category]}" for category in sorted(counts))
    return f"{total} tests quarantined (by category: {by_category or 'none'})"
