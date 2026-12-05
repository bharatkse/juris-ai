from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from agentic.orchestration.timing import TurnTimer


def test_phases_are_summed_logged_once_and_set_on_the_span(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="agentic.orchestration.timing")
    timer = TurnTimer()
    for name in ("authorize", "plan", "execute", "execute", "guardrails"):
        with timer.phase(name):
            pass
    span = MagicMock()

    timer.report(current_span=span, request_id="r", outcome="ok")

    lines = [r for r in caplog.records if getattr(r, "operation", None) == "turn_timing"]
    assert len(lines) == 1
    assert set(lines[0].phases_ms) == {"authorize", "plan", "execute", "guardrails"}
    names = {call.args[0] for call in span.set_attribute.call_args_list}
    assert {"turn.plan_ms", "turn.execute_ms", "turn.total_ms", "turn.outcome"} <= names
