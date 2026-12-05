"""
Per-phase wall-clock timing for one chat turn.

A turn is authorize -> plan -> execute -> validate -> aggregate ->
guardrails, all inside the request deadline (core.deadline) that
AIOrchestrator.handle()/stream() open. The planner's time used to be
invisible next to the agent's own 120 s clock (it ran before that clock
started); this records every phase so one log line per turn, and the
orchestration span's attributes, show where the time went.

Phases that run more than once in a turn (execute/validate/aggregate/
guardrails on a guardrail regenerate) are summed.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from adapters.observability.logger import get_logger
from core.deadline import remaining_seconds

log = get_logger(__name__)

PHASES = ("authorize", "plan", "execute", "validate", "aggregate", "guardrails")


class TurnTimer:
    """Milliseconds per phase for one turn."""

    def __init__(self) -> None:
        self._started = time.perf_counter()
        self._phases: dict[str, float] = {}
        self._deadline_left_at_start = remaining_seconds()

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            self._phases[name] = self._phases.get(name, 0.0) + elapsed

    def phases_ms(self) -> dict[str, int]:
        return {name: round(self._phases[name]) for name in PHASES if name in self._phases}

    def total_ms(self) -> int:
        return round((time.perf_counter() - self._started) * 1000)

    def report(self, *, current_span: Any, request_id: str, outcome: str) -> None:
        """One INFO line per turn, and the same numbers on the span."""

        phases = self.phases_ms()
        total = self.total_ms()
        for name, value in phases.items():
            current_span.set_attribute(f"turn.{name}_ms", value)
        current_span.set_attribute("turn.total_ms", total)
        current_span.set_attribute("turn.outcome", outcome)

        log.info(
            "Turn timing: total=%dms %s outcome=%s.",
            total,
            " ".join(f"{name}={value}ms" for name, value in phases.items()),
            outcome,
            extra={
                "operation": "turn_timing",
                "request_id": request_id,
                "total_ms": total,
                "phases_ms": phases,
                "deadline_seconds_at_start": (
                    None
                    if self._deadline_left_at_start is None
                    else round(self._deadline_left_at_start, 1)
                ),
                "outcome": outcome,
            },
        )
