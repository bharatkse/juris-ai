"""
The DRAFTING intent (JA-125): the planner picks it for requests to draft a
document, carries it to every step's metadata, and routes the draft to the
legal agent; a question about a section is not a drafting request.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from agentic.planning.planner import ExecutionPlanner
from agentic.planning.templates import PlanTemplateRegistry
from agentic.planning.validator import ExecutionPlanValidator
from core.dto.planning import ExecutionPlanDTO, ExecutionStepDTO
from core.enums import AgentTypeEnum, ExecutionModeEnum, IntentEnum
from tests.builders.agentic.planning import build_context, build_planning_request

DRAFTING_PROMPTS = (
    "draft rent agreement, location Ahmedabad, Gujarat",
    "draft rent aggrement and location is ahmedabad gujarat",
    "draft a mutual NDA between two Indian companies",
    "draft a legal notice for unpaid rent",
    "Can you prepare an affidavit for a change of name?",
    "Please write a reply to the legal notice I received",
)

NOT_DRAFTING = (
    "what is section 106 of TPA",
    "Is this draft agreement valid?",
    "Review the draft agreement",
    "What should a rent agreement in Gujarat contain?",
    "make a list of cases on eviction",
)


def _planner(llm_plan: ExecutionPlanDTO | None = None) -> tuple[ExecutionPlanner, Mock]:
    llm = Mock()
    llm.generate = AsyncMock(
        return_value=llm_plan,
        side_effect=None if llm_plan else AssertionError("the LLM planner was called"),
    )
    planner = ExecutionPlanner(
        template_registry=PlanTemplateRegistry(),
        llm_planner=llm,
        validator=ExecutionPlanValidator(),
    )
    return planner, llm


@pytest.mark.parametrize("message", DRAFTING_PROMPTS)
def test_the_template_picks_drafting_for_a_request_to_draft(message: str) -> None:
    plan = PlanTemplateRegistry().resolve(request=build_planning_request(message))

    assert plan is not None
    assert plan.intent is IntentEnum.DRAFTING
    (step,) = plan.steps
    assert step.agent is AgentTypeEnum.LEGAL


@pytest.mark.parametrize("message", NOT_DRAFTING)
def test_the_template_does_not_pick_drafting_otherwise(message: str) -> None:
    plan = PlanTemplateRegistry().resolve(request=build_planning_request(message))

    assert plan is None or plan.intent is not IntentEnum.DRAFTING


@pytest.mark.asyncio
@pytest.mark.parametrize("message", DRAFTING_PROMPTS[:4])
async def test_a_drafting_plan_carries_its_intent_to_every_step(message: str) -> None:
    planner, llm = _planner()

    plan = await planner.create_plan(context=build_context(message=message))

    assert plan.intent is IntentEnum.DRAFTING
    assert all(step.metadata == {"intent": "drafting"} for step in plan.steps)
    llm.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_llm_drafting_plan_carries_its_intent_too() -> None:
    llm_plan = ExecutionPlanDTO(
        intent=IntentEnum.DRAFTING,
        mode=ExecutionModeEnum.SEQUENTIAL,
        steps=(ExecutionStepDTO(id="d", agent=AgentTypeEnum.LEGAL, instruction="Draft it."),),
    )
    planner, _ = _planner(llm_plan)

    plan = await planner.create_plan(
        context=build_context(message="I'd like a sale deed for my flat in Surat")
    )

    assert plan.steps[0].metadata == {"intent": "drafting"}


@pytest.mark.asyncio
async def test_other_plans_get_no_step_intent() -> None:
    llm_plan = ExecutionPlanDTO(
        intent=IntentEnum.LEGAL_RESEARCH,
        mode=ExecutionModeEnum.SEQUENTIAL,
        steps=(ExecutionStepDTO(id="a", agent=AgentTypeEnum.LEGAL, instruction="Answer."),),
    )
    planner, _ = _planner(llm_plan)

    plan = await planner.create_plan(context=build_context(message="what is section 106 of TPA"))

    assert plan.intent is IntentEnum.LEGAL_RESEARCH
    assert plan.steps[0].metadata == {}


def test_the_planner_prompt_describes_the_drafting_intent() -> None:
    from pathlib import Path

    import agentic.planning.prompts as prompts

    text = (Path(prompts.__file__).parent / "templates" / "planning.md").read_text()

    assert "### drafting" in text
    assert "what is section 106 of TPA" in text
