"""
Feature markers and the (preexisting-only) quarantine.

Both RAG modes and both routing modes are supported configurations, so a
test that needs one says so:

- ``@pytest.mark.requires_rag`` -- skipped while RAG is off
  ("requires RAG_ENABLED=true").
- ``@pytest.mark.requires_remote_routing`` -- skipped while the planner
  runs on the local model only ("requires ROUTING_LLM_PROVIDER=default").

The flags come from the same settings the app bootstraps from (env, then
services/juris-api/.env); CI runs the suite once per RAG mode.

``tests/quarantine.yaml`` holds only tests that were already failing before
the change that found them (category ``preexisting``), each with an
``expires`` date: they are skipped in every mode, and an expired entry
fails the run so it can't be forgotten.
"""

from __future__ import annotations

import fnmatch
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import pytest
import yaml

REGISTRY_PATH = Path(__file__).with_name("quarantine.yaml")

PREEXISTING = "preexisting"

REQUIRES_RAG = "requires_rag"
REQUIRES_REMOTE_ROUTING = "requires_remote_routing"
SKIP_REASONS = {
    REQUIRES_RAG: "requires RAG_ENABLED=true",
    REQUIRES_REMOTE_ROUTING: "requires ROUTING_LLM_PROVIDER=default",
}


@dataclass(frozen=True, slots=True)
class FeatureFlags:
    rag_enabled: bool = True
    local_routing: bool = False


@dataclass(frozen=True, slots=True)
class QuarantineEntry:
    pattern: str
    reason: str
    added: date
    expires: date
    owner: str | None = None

    def matches(self, nodeid: str) -> bool:
        return nodeid == self.pattern or fnmatch.fnmatchcase(nodeid, self.pattern)


def load_registry(
    path: Path = REGISTRY_PATH, *, today: date | None = None
) -> tuple[QuarantineEntry, ...]:
    """The registry's entries. Malformed or expired entries fail the run."""

    today = today or date.today()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries: list[QuarantineEntry] = []
    for index, item in enumerate(raw.get("quarantine") or []):
        if not isinstance(item, dict):
            raise ValueError(f"{path}: entry {index} is not a mapping.")
        missing = [
            key for key in ("test", "reason", "category", "added", "expires") if not item.get(key)
        ]
        if missing:
            raise ValueError(f"{path}: entry {index} is missing {', '.join(missing)}.")
        if item["category"] != PREEXISTING:
            raise ValueError(
                f"{path}: entry {index} has category {item['category']!r}; only "
                f"{PREEXISTING!r} is allowed. A test that needs a feature takes a "
                "marker (requires_rag, requires_remote_routing) instead."
            )
        entry = QuarantineEntry(
            pattern=str(item["test"]),
            reason=str(item["reason"]),
            added=_date(item["added"]),
            expires=_date(item["expires"]),
            owner=item.get("owner"),
        )
        if entry.expires < today:
            raise ValueError(
                f"{path}: the quarantine of {entry.pattern} expired on {entry.expires}. "
                "Fix the test (or extend the date with a reason)."
            )
        entries.append(entry)
    return tuple(entries)


def _date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


class _Item(Protocol):
    nodeid: str

    def iter_markers(self, name: str | None = None) -> Iterable[Any]: ...

    def add_marker(self, marker: Any) -> None: ...


def skip_reason(
    item: _Item, entries: Iterable[QuarantineEntry], flags: FeatureFlags
) -> tuple[str, str] | None:
    """(label, reason) when ``item`` is skipped under ``flags``."""

    if not flags.rag_enabled and _marked(item, REQUIRES_RAG):
        return REQUIRES_RAG, SKIP_REASONS[REQUIRES_RAG]
    if flags.local_routing and _marked(item, REQUIRES_REMOTE_ROUTING):
        return REQUIRES_REMOTE_ROUTING, SKIP_REASONS[REQUIRES_REMOTE_ROUTING]
    for entry in entries:
        if entry.matches(item.nodeid):
            return PREEXISTING, f"quarantined until {entry.expires}: {entry.reason}"
    return None


def _marked(item: _Item, name: str) -> bool:
    return any(True for _ in item.iter_markers(name=name))


def apply_skips(
    items: Iterable[_Item], entries: Iterable[QuarantineEntry], *, flags: FeatureFlags
) -> Counter[str]:
    counts: Counter[str] = Counter()
    entries = tuple(entries)
    for item in items:
        hit = skip_reason(item, entries, flags)
        if hit is None:
            continue
        label, reason = hit
        item.add_marker(pytest.mark.skip(reason=reason))
        counts[label] += 1
    return counts


def summary_line(counts: Counter[str], flags: FeatureFlags) -> str:
    mode = f"RAG_ENABLED={'true' if flags.rag_enabled else 'false'}, " + (
        "ROUTING_LLM_PROVIDER=local" if flags.local_routing else "ROUTING_LLM_PROVIDER=default"
    )
    by_label = ", ".join(f"{label}={counts[label]}" for label in sorted(counts)) or "none"
    return f"Feature mode {mode}: {sum(counts.values())} tests skipped ({by_label})"
