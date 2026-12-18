"""
Provisional answers on /chat/stream (runtime setting chat.provisional_stream).

With the setting on, AIOrchestrator._stream() sends, besides the final
answer:

- progress: ``message`` events with empty content and
  ``metadata = {"status": "working", "phase": ...}`` (planning, answering,
  searching, drafting, checking, revising);
- the agent's draft answer as soon as the agent proposes it, before the
  answer gate and the harmful-content judge, with personal data already
  redacted (the same PII detector, allowlist and evidence provenance as the
  final review): ``metadata = {"status": "provisional", "mode": "snapshot"}``,
  content replacing any earlier draft;
- at the end, if the reviewed answer differs from the last draft sent, one
  ``correction`` event whose content replaces everything shown, with
  ``metadata = {"status": "corrected", "mode": "snapshot", "reason": ...}``.

What is persisted, and what the ``complete`` event describes, is always the
reviewed answer. Drafts are only sent for single-step plans: with several
agents, each agent's draft would replace the other's.

Whatever the setting, _stream() also sends a ``progress`` chunk on each
phase change (phase_chunk(): planning, searching, drafting, reviewing), so
a long turn shows activity and keeps proxies from timing it out (JA-125).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable
from contextlib import suppress
from typing import TYPE_CHECKING, Literal, TypeVar

from agentic.orchestration.schemas.response import OrchestratorStreamChunk
from core.stream_events import DraftAnswer, Progress, StreamEvent, StreamEventSink

if TYPE_CHECKING:
    from agentic.guardrails.service import OutputGuardrailService

T = TypeVar("T")

CorrectionReason = Literal[
    # the answer gate or a retry replaced the draft (unverified, no sources,
    # a corrective retrieval's new answer, a turn that ran out of time)
    "answer_replaced",
    # the full review redacted more than the draft's PII pass
    "redacted",
    # the harmful-content judge blocked the answer: the refusal replaces it
    "blocked",
    # the turn ended without an answer (failed, or waiting for approval)
    "no_answer",
    # a blocked answer is being regenerated: the draft is withdrawn
    "revising",
]


def progress_chunk(phase: str) -> OrchestratorStreamChunk:
    return OrchestratorStreamChunk(
        content="",
        metadata={"status": "working", "phase": phase},
    )


# The runtime's phases, folded into the four the `progress` event names
# (api.md): the agent writing or rewriting its answer is "drafting", the
# answer checks are "reviewing".
_PUBLIC_PHASES = {
    "planning": "planning",
    "answering": "drafting",
    "searching": "searching",
    "drafting": "drafting",
    "revising": "drafting",
    "checking": "reviewing",
}


def phase_chunk(phase: str) -> OrchestratorStreamChunk:
    """A ``progress`` event: sent whatever chat.provisional_stream is."""

    return OrchestratorStreamChunk(
        content="",
        event="progress",
        metadata={"phase": _PUBLIC_PHASES.get(phase, phase)},
    )


def progress_chunks(
    phase: str,
    *,
    provisional: ProvisionalStream | None,
) -> list[OrchestratorStreamChunk]:
    """The chunks a phase change sends: always the ``progress`` event, and
    with chat.provisional_stream on also its working ``message``."""

    chunks = [phase_chunk(phase)]
    if provisional is not None:
        chunks.append(progress_chunk(phase))
    return chunks


class ProvisionalStream:
    """One turn's provisional drafts: what was sent and whether it held."""

    def __init__(
        self,
        *,
        guardrails: OutputGuardrailService,
        drafts_enabled: bool = True,
    ) -> None:
        self._guardrails = guardrails
        self.drafts_enabled = drafts_enabled
        self.sent: str | None = None
        self.last_draft: str | None = None

    async def on_event(self, event: StreamEvent) -> OrchestratorStreamChunk | None:
        if isinstance(event, Progress):
            return progress_chunk(event.phase)
        if isinstance(event, DraftAnswer) and self.drafts_enabled:
            return await self._draft(event)
        return None

    async def _draft(self, draft: DraftAnswer) -> OrchestratorStreamChunk | None:
        text = await self._guardrails.redact_pii(
            content=draft.text,
            evidence_text="\n".join(draft.evidence),
        )
        text = text.strip()
        self.last_draft = draft.text.strip()
        if not text or text == self.sent:
            return None
        self.sent = text
        return OrchestratorStreamChunk(
            content=text,
            metadata={"status": "provisional", "mode": "snapshot"},
        )

    def withdraw(self) -> OrchestratorStreamChunk | None:
        """Clear a shown draft before a regenerate attempt."""

        if self.sent is None:
            return None
        self.sent = None
        self.last_draft = None
        return self._correction("", "revising")

    def settle(
        self,
        *,
        final_text: str,
        reason: CorrectionReason,
    ) -> OrchestratorStreamChunk | None:
        """
        The correction to send for the turn's final text, or None when the
        draft already shown is the final text. Call only when a draft was
        sent (``self.sent is not None``).
        """

        if final_text.strip() == self.sent:
            return None
        self.sent = final_text.strip()
        return self._correction(final_text, reason)

    def reason_for(self, *, answer_text: str) -> CorrectionReason:
        """Why the reviewed answer differs from the last draft."""

        if answer_text.strip() != self.last_draft:
            return "answer_replaced"
        return "redacted"

    @staticmethod
    def _correction(content: str, reason: CorrectionReason) -> OrchestratorStreamChunk:
        return OrchestratorStreamChunk(
            content=content,
            event="correction",
            metadata={"status": "corrected", "mode": "snapshot", "reason": reason},
        )


async def _chunks_for(
    event: StreamEvent,
    provisional: ProvisionalStream | None,
) -> list[OrchestratorStreamChunk]:
    if isinstance(event, Progress):
        return progress_chunks(event.phase, provisional=provisional)
    if provisional is None:
        # Drafts are shown only with chat.provisional_stream on.
        return []
    chunk = await provisional.on_event(event)
    return [] if chunk is None else [chunk]


async def forward_while_running(
    work: Awaitable[T],
    *,
    sink: StreamEventSink,
    provisional: ProvisionalStream | None,
    result: list[T],
) -> AsyncGenerator[OrchestratorStreamChunk, None]:
    """
    Run ``work`` as a task and yield the chunks its stream events produce
    while it runs; on success its value is appended to ``result``. Its
    exception propagates. If the caller stops early (the client went
    away), the task is cancelled and awaited.
    """

    task = asyncio.ensure_future(work)
    try:
        while True:
            getter = asyncio.ensure_future(sink.get())
            done, _ = await asyncio.wait(
                {task, getter},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if getter in done:
                for chunk in await _chunks_for(getter.result(), provisional):
                    yield chunk
            else:
                getter.cancel()
                with suppress(asyncio.CancelledError):
                    await getter
            if task in done:
                break

        for event in sink.drain():
            for chunk in await _chunks_for(event, provisional):
                yield chunk

        result.append(task.result())
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
