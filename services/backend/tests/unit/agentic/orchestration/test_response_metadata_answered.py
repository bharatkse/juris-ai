from __future__ import annotations

import pytest

from agentic.agents.runtime.lifecycle.termination import TerminationReason
from agentic.execution.aggregation.schemas import AggregationMetadata
from agentic.orchestration.orchestrator import _to_response_metadata
from core.enums import IntentEnum

ANSWERED = {None, TerminationReason.COMPLETED.value, TerminationReason.USER_INPUT_REQUIRED.value}


@pytest.mark.parametrize("reason", [None, *[reason.value for reason in TerminationReason]])
def test_only_real_replies_are_marked_answered(reason: str | None) -> None:
    metadata = _to_response_metadata(
        AggregationMetadata(termination_reason=reason, answer_basis="general_knowledge")
    )

    assert metadata.answered is (reason in ANSWERED)
    assert metadata.answer_basis == "general_knowledge"


@pytest.mark.parametrize(
    ("intent", "expected"),
    [
        (IntentEnum.DRAFTING, "drafting"),
        ("drafting", "drafting"),
        (IntentEnum.LEGAL_RESEARCH, None),
        (IntentEnum.GENERAL, None),
        (None, None),
    ],
)
def test_only_a_drafting_plan_marks_the_response_drafting(
    intent: IntentEnum | str | None, expected: str | None
) -> None:
    """Clients show "Review with a lawyer before use" for intent drafting (JA-125)."""

    metadata = _to_response_metadata(AggregationMetadata(), intent=intent)

    assert metadata.intent == expected
    assert ("intent" in metadata.model_dump(exclude_none=True)) is (expected is not None)
