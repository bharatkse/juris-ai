"""
Aggregation models.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from agentic.orchestration.schemas.response import AnswerGeneration, Citation, Source
from core.enums import AnswerBasisEnum, AnswerCompletenessEnum

# Termination reasons a step ends with an answer. A turn is answered when
# its aggregated reason is one of these, or None (a step that never set one).
ANSWERED_TERMINATION_REASONS = frozenset({"completed", "user_input_required"})


class AggregationMetadata(BaseModel):
    """
    Metadata produced during response aggregation.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    agents: list[str] = Field(
        default_factory=list,
    )

    merged_responses: int = 0

    # The first reason a step ended without an answer (not in
    # ANSWERED_TERMINATION_REASONS), else the first one set. The rest are
    # first-non-None-wins across responses: these are per-response values in AgentResponseDTO.metadata (a free-form dict
    # AgentResponseMapper.map() builds), not summable. Previously dropped entirely by
    # ResponseAggregator._aggregate_metadata(), so a NEED_INPUT
    # turn's "user_input_required" reason (and a FINAL turn's
    # groundedness/relevance score) never survived aggregation.
    termination_reason: str | None = None

    groundedness: float | None = None

    relevance: float | None = None

    # AnswerEvaluationSummary.answer_basis of the first response that has one.
    answer_basis: AnswerBasisEnum | None = None

    # INCOMPLETE when any step's answer is, else LIST_MAY_BE_SHORT when one is.
    completeness: AnswerCompletenessEnum | None = None

    # One per step whose model call answered, in plan order.
    generations: list[AnswerGeneration] = Field(default_factory=list)


class AggregatedResponse(BaseModel):
    """
    Final aggregated response.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    content: str

    citations: list[Citation] = Field(
        default_factory=list,
    )

    sources: list[Source] = Field(
        default_factory=list,
    )

    metadata: AggregationMetadata = Field(
        default_factory=AggregationMetadata,
    )


class AggregationResult(BaseModel):
    """
    Result of aggregating multiple agent responses.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    response: AggregatedResponse

    warnings: list[str] = Field(
        default_factory=list,
    )
