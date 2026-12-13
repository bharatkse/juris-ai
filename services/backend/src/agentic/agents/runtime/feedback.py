"""
Runtime feedback notes.

Short notes the runtime adds to an agent's reasoning context to steer
its next reasoning call: the answer-quality gate's notes on a rejected
answer, and the runtime's notes on a recoverable error (an invalid
decision, a tool the agent may not use, a failed tool call).

They reach the model as a SYSTEM block (the runtime writes them; see
BasePromptBuilder.build_runtime_notes), but they are not evidence: an
answer can't be grounded in them (the gate excludes them) and they are
never cited (AgentResponseMapper excludes them).

A note's own text is only what the runtime wrote. A fragment it did not
write -- a failed tool's error message, an uploaded file's name or its
declared type -- goes in ``reference`` instead, and the prompt builder
sends it in a USER-role reference block (review S6); the note then says
"see reference material".
"""

from __future__ import annotations

from core.dto.tool import RetrievedContentDTO
from core.enums import RetrievalSourceEnum

EVALUATION_FEEDBACK = "evaluation_feedback"
CORRECTIVE_RETRIEVAL_FEEDBACK = "corrective_retrieval_feedback"
RUNTIME_FEEDBACK = "runtime_feedback"

# RetrievedContentDTO.metadata key for a note's untrusted fragment.
REFERENCE_KEY = "reference"

FEEDBACK_SOURCE_TYPES = frozenset(
    {EVALUATION_FEEDBACK, CORRECTIVE_RETRIEVAL_FEEDBACK, RUNTIME_FEEDBACK},
)


def is_feedback(item: RetrievedContentDTO) -> bool:
    """Whether a reasoning-context item is a runtime or gate note."""

    return item.metadata.get("source_type") in FEEDBACK_SOURCE_TYPES


def runtime_feedback(content: str, *, reference: str | None = None) -> RetrievedContentDTO:
    """
    A note telling the model why its last step was rejected.

    ``content`` must be text the runtime wrote. Anything quoted from
    elsewhere goes in ``reference`` (see the module docstring).
    """

    metadata: dict[str, str] = {"source_type": RUNTIME_FEEDBACK}
    if reference:
        metadata[REFERENCE_KEY] = reference

    return RetrievedContentDTO(
        source=RetrievalSourceEnum.MEMORY,
        source_name=RUNTIME_FEEDBACK,
        content=content,
        score=None,
        metadata=metadata,
    )


def note_reference(item: RetrievedContentDTO) -> str | None:
    """A note's untrusted fragment, if it has one."""

    value = item.metadata.get(REFERENCE_KEY)
    return value if isinstance(value, str) and value.strip() else None
