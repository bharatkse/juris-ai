"""
Turn-scoped carrier for provisional stream events (chat.provisional_stream).

The agent runtime runs inside the LangGraph graph, several layers below
AIOrchestrator._stream(), which is what talks to the client. When the
orchestrator opens a scope, the runtime can hand it the agent's draft
answer (before the answer gate) and coarse progress, through this module,
without either layer importing the other. Same pattern as core.deadline
and core.usage: a ContextVar holding a per-turn object. Tasks copy the
context, so the graph's nodes see the scope the orchestrator opened.

Outside a scope (handle(), resume(), the setting off, tests) publishing
is a no-op.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DraftAnswer:
    """An agent's proposed FINAL answer, before the answer gate.

    ``evidence`` is the evidence the answer will be gated against; the
    orchestrator uses it for the PII detector's provenance check, as the
    output guardrails do for the final answer.
    """

    text: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Progress:
    phase: str


StreamEvent = DraftAnswer | Progress


class StreamEventSink:
    """Unbounded queue of a turn's events, read by the orchestrator."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[StreamEvent] = asyncio.Queue()

    def put(self, event: StreamEvent) -> None:
        self._queue.put_nowait(event)

    async def get(self) -> StreamEvent:
        return await self._queue.get()

    def drain(self) -> list[StreamEvent]:
        events: list[StreamEvent] = []
        while not self._queue.empty():
            events.append(self._queue.get_nowait())
        return events


_sink: ContextVar[StreamEventSink | None] = ContextVar("stream_event_sink", default=None)


@contextmanager
def stream_event_scope() -> Iterator[StreamEventSink]:
    """Open a sink for this turn; publishing reaches it until exit."""

    sink = StreamEventSink()
    token = _sink.set(sink)
    try:
        yield sink
    finally:
        _sink.reset(token)


def publish_draft(text: str, *, evidence: tuple[str, ...] = ()) -> None:
    sink = _sink.get()
    if sink is not None and text.strip():
        sink.put(DraftAnswer(text=text, evidence=evidence))


def publish_progress(phase: str) -> None:
    sink = _sink.get()
    if sink is not None:
        sink.put(Progress(phase=phase))
