from __future__ import annotations

import pytest

from agentic.agents.runtime.lifecycle.termination import TerminationReason
from agentic.execution.aggregation.schemas import AggregationMetadata
from agentic.orchestration.orchestrator import _to_response_metadata

ANSWERED = {None, TerminationReason.COMPLETED.value, TerminationReason.USER_INPUT_REQUIRED.value}


@pytest.mark.parametrize("reason", [None, *[reason.value for reason in TerminationReason]])
def test_only_real_replies_are_marked_answered(reason: str | None) -> None:
    metadata = _to_response_metadata(
        AggregationMetadata(termination_reason=reason, answer_basis="general_knowledge")
    )

    assert metadata.answered is (reason in ANSWERED)
    assert metadata.answer_basis == "general_knowledge"
