"""
Input screening contract: checking a user's chat message for prompt
attacks (instruction overrides, jailbreaks, prompt extraction) before any
model acts on it (review S6).

ChatService runs the screener alongside memory retrieval and waits for it
before orchestration; the implementation lives in
agentic/guardrails/input.py and is injected by wiring/, so the
application layer depends only on this protocol.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class ClassifierStatusEnum(StrEnum):
    """What happened to the classifier layer for one message."""

    # No classifier configured (INPUT_GUARD_MODEL empty), or the heuristic
    # layer already rejected the message.
    SKIPPED = "skipped"
    OK = "ok"
    # It failed or timed out; INPUT_GUARD_FAIL_MODE decided the outcome.
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class InputScreenVerdict:
    """
    Whether a message may go on to the models. ``reasons`` are category
    labels (e.g. "heuristic:INSTRUCTION_OVERRIDE", "classifier"), never the
    matched text, which is user data.
    """

    allowed: bool

    reasons: tuple[str, ...] = ()

    classifier: ClassifierStatusEnum = ClassifierStatusEnum.SKIPPED

    # The classifier's highest window score, when it ran.
    score: float | None = None

    # The score reached INPUT_GUARD_THRESHOLD. With
    # INPUT_GUARD_CLASSIFIER_ACTION=monitor the message is still allowed
    # (flagged, allowed); with "reject" it is refused.
    flagged: bool = False


class InputScreenerProtocol(Protocol):
    """Screens one user message."""

    async def screen(self, text: str) -> InputScreenVerdict: ...
