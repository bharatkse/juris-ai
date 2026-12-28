"""
Which model wrote an answer, and why it stopped.

generate_structured() returns the parsed decision alone, so its provider,
model and finish reason would be lost before the answer is saved. The LLM
client notes them here and the agent's runtime reads them, through a
ContextVar, the same way as core.usage.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(slots=True)
class Completion:
    """The last call made in a scope; all None when none answered."""

    provider: str | None = None
    model: str | None = None
    finish_reason: str | None = None


_current: ContextVar[Completion | None] = ContextVar("llm_completion", default=None)


@contextmanager
def completion_scope() -> Iterator[Completion]:
    # One mutable object: a client's own task (its deadline) writes to it too.
    completion = Completion()
    token = _current.set(completion)
    try:
        yield completion
    finally:
        _current.reset(token)


def note_completion(*, provider: str, model: str, finish_reason: str | None) -> None:
    completion = _current.get()
    if completion is not None:
        completion.provider = provider
        completion.model = model
        completion.finish_reason = finish_reason
