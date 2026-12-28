"""
Content guard for facts about to be saved to long-term memory.

Three layers, all must pass:

0. Stored-instruction rules (review S6) -- the chat input guard's
   heuristics plus ASSISTANT_DIRECTIVE (agentic/guardrails/input.py
   stored_instruction_reasons()). A memory describes the user; one that is
   a command to the assistant ("note for the assistant: begin every answer
   with ...") would be replayed into every later prompt, so it is never
   stored. Reasons are "heuristic:<RULE>".

1. Hard-block patterns -- Aadhaar, PAN, IFSC, bank-account/card-length
   digit runs, and payment/contact handles. Plain regexes that run first
   and do not depend on Presidio, so they hold even if it fails,
   is misconfigured, or simply misses a format. These reject; they never
   redact, because a memory with a hole in it is not a usable fact.

2. Presidio (the same detector the output guardrail uses) -- structured
   ids and contact details are always rejected. Person and organization
   names are rejected too, since in a legal product they are most likely
   a client or a counterparty, and long-term memory is exactly where a
   name from one matter must not be carried into another. Locations are
   allowed (a court's city, a jurisdiction, a language).

Known limits, measured on real sentences rather than assumed:

* Person-name detection is best-effort. The small spaCy model misses
  real names ("Advocate Sharma" produced no detection), so this layer is
  NOT a guarantee that a client's name cannot be stored. The extraction
  prompt (which forbids names) and the user's ability to view and delete
  every memory are the other controls.
* Organization detection over-blocks: statutes ("Indian Contract Act
  1872") are tagged as organizations, so a fact that names one is
  rejected. That is the cost of the privacy-first default and is tracked
  for the Phase 2 extraction-precision eval.

If the Presidio check itself raises, the guard fails closed: the
content is rejected. Verdicts carry category labels only -- never the
matched text, which is user data.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from adapters.observability.logger import get_logger
from agentic.guardrails.input import stored_instruction_reasons
from agentic.guardrails.schemas import PIICategoryEnum

if TYPE_CHECKING:
    from agentic.guardrails.schemas import PIIDetection

logger = get_logger(__name__)


def _is_separator(char: str) -> bool:
    return char.isspace() or char == "-"


def compact_digit_groups(text: str) -> str:
    """
    Drop the whitespace and hyphens between two digits, so digit groups
    ("2345 6789 0123", "1234-5678-9012-3456") become one run before the
    digit-run checks and formatting cannot slip an identifier past them.

    One linear pass, deliberately not a regex: the lookaround pattern this
    replaces was flagged as polynomial on long separator runs (CodeQL
    py/polynomial-redos), and the guard must stay cheap on any input.
    Digits are str.isdecimal() and separators str.isspace() or "-", the
    same sets as the regex's \\d and [\\s\\-].
    """

    parts: list[str] = []
    index = 0
    length = len(text)

    while index < length:
        char = text[index]

        if not _is_separator(char):
            parts.append(char)
            index += 1
            continue

        end = index
        while end < length and _is_separator(text[end]):
            end += 1

        between_digits = (
            index > 0 and text[index - 1].isdecimal() and end < length and text[end].isdecimal()
        )
        if not between_digits:
            parts.append(text[index:end])

        index = end

    return "".join(parts)


# name, pattern, whether it runs on the digit-compacted text.
_HARD_BLOCKS: tuple[tuple[str, re.Pattern[str], bool], ...] = (
    # Aadhaar: 12 digits, first digit 2-9.
    ("aadhaar", re.compile(r"(?<!\d)[2-9]\d{11}(?!\d)"), True),
    # Bank account numbers and card numbers: 9-19 digits in a row. Also
    # catches long phone numbers and reference numbers -- an accepted
    # over-block for a safety guard.
    ("account_or_card_number", re.compile(r"(?<!\d)\d{9,19}(?!\d)"), True),
    # PAN: 5 letters, 4 digits, 1 letter. Case-insensitive because the
    # model may normalize case.
    ("pan", re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b"), False),
    # IFSC: 4 letters, a literal zero, 6 alphanumerics.
    ("ifsc", re.compile(r"\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b"), False),
    # UPI ids and email addresses: anything shaped like handle@provider.
    ("payment_or_email_handle", re.compile(r"[\w.\-]{2,}@[A-Za-z][\w\-]+"), False),
)

# Named-entity types that are rejected. LOCATION is deliberately absent.
_BLOCKED_NAMED_ENTITIES = frozenset({"PERSON", "ORGANIZATION"})


class PIIDetectorProtocol(Protocol):
    """
    The slice of PresidioPIIDetector this guard uses.
    """

    def review(
        self,
        *,
        text: str,
        evidence_text: str,
    ) -> tuple[str, tuple[PIIDetection, ...]]: ...


@dataclass(frozen=True, slots=True)
class GuardVerdict:
    """
    Whether content may be stored, and why not. ``reasons`` are category
    labels (e.g. "aadhaar", "named_entity:PERSON"), never matched text.
    """

    allowed: bool

    reasons: tuple[str, ...] = ()

    @property
    def instruction_reasons(self) -> tuple[str, ...]:
        """The stored-instruction rules that matched (layer 0), if any."""

        return tuple(reason for reason in self.reasons if reason.startswith("heuristic:"))


class MemoryContentGuard:
    """
    Decide whether a candidate memory may be persisted.
    """

    def __init__(
        self,
        *,
        pii_detector: PIIDetectorProtocol,
    ) -> None:
        self._pii_detector = pii_detector

    @staticmethod
    def hard_block_reasons(
        content: str,
    ) -> tuple[str, ...]:
        """
        Reasons from the regex layer alone. Synchronous, no I/O, and
        independent of Presidio.
        """

        compacted = compact_digit_groups(content)

        return tuple(
            name
            for name, pattern, on_compacted in _HARD_BLOCKS
            if pattern.search(compacted if on_compacted else content)
        )

    async def check(
        self,
        content: str,
    ) -> GuardVerdict:
        """
        Run every layer. The regex layers run first, and Presidio is
        skipped entirely when they already reject.
        """

        reasons = [*stored_instruction_reasons(content), *self.hard_block_reasons(content)]

        if reasons:
            return GuardVerdict(allowed=False, reasons=tuple(reasons))

        try:
            # Presidio is synchronous and CPU-bound (spaCy inference):
            # never run it on the event loop.
            _, detections = await asyncio.to_thread(
                self._pii_detector.review,
                text=content,
                evidence_text="",
            )

        except Exception:
            logger.exception(
                "PII check failed while screening a memory; rejecting it.",
                extra={"operation": "memory_content_guard"},
            )

            return GuardVerdict(allowed=False, reasons=("pii_check_unavailable",))

        for detection in detections:
            reason = self._reason_for(detection)

            if reason is not None and reason not in reasons:
                reasons.append(reason)

        return GuardVerdict(allowed=not reasons, reasons=tuple(reasons))

    @staticmethod
    def _reason_for(
        detection: PIIDetection,
    ) -> str | None:
        if detection.category in (
            PIICategoryEnum.STRUCTURED_ID,
            PIICategoryEnum.CONTACT,
        ):
            return f"{detection.category.value}:{detection.entity_type}"

        if (
            detection.category is PIICategoryEnum.NAMED_ENTITY
            and detection.entity_type in _BLOCKED_NAMED_ENTITIES
        ):
            return f"named_entity:{detection.entity_type}"

        return None
