"""
Planning domain models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.dto.tool import ToolSpecDTO
from core.dto.user_memory import UserMemoryContextItem
from core.enums import AgentTypeEnum, ExecutionModeEnum, IntentEnum
from core.models.conversation import ConversationMessageSchema


@dataclass(slots=True, frozen=True)
class AgentCapabilityDTO:
    """
    What the planner is told about one agent it may assign steps to: its
    name, what it's for, and the tools its policy allows (the same
    ToolRegistry.describe() output the agent itself is given as its
    tool_catalog).
    """

    agent: AgentTypeEnum

    description: str

    tools: tuple[ToolSpecDTO, ...] = ()


@dataclass(slots=True, frozen=True)
class PlanningRequestDTO:
    """
    Planner request.
    """

    message: str

    history: tuple[ConversationMessageSchema, ...] = ()

    user_memory: tuple[UserMemoryContextItem, ...] = ()

    # Filled by LLMPlanGenerator from the agent registry and agent
    # policies (AgentCapabilityCatalog) just before the planning prompt
    # is built; empty on the template path, which doesn't need it.
    agent_capabilities: tuple[AgentCapabilityDTO, ...] = ()

    metadata: dict[str, Any] = field(
        default_factory=dict,
    )


@dataclass(slots=True, frozen=True)
class ExecutionStepDTO:
    """
    Single execution step.

    A step describes what the executor should dispatch.
    It does not contain runtime execution state.

    Attributes:
        id:
            Stable identifier for the step within the plan.

        agent:
            Agent responsible for reasoning for this step.

        instruction:
            Planner-generated instruction for the agent.

        depends_on:
            IDs of steps that must complete before this step
            becomes eligible for execution.

            This is the authoritative execution dependency
            relationship.

        stage:
            Planner-level grouping metadata.

            Stage is not an execution dependency mechanism.
            Execution dependencies must be represented using
            depends_on.

        arguments:
            Structured arguments supplied to the agent.

        metadata:
            What the runtime knows about the step that is not for the
            model: rendered into no prompt and passed to no tool, unlike
            ``arguments``. ``"intent"``: the plan's intent when the step
            needs it (``"drafting"``, set by ExecutionPlanner).
    """

    id: str

    agent: AgentTypeEnum

    instruction: str

    depends_on: tuple[str, ...] = ()

    stage: int = 1

    arguments: dict[str, Any] = field(
        default_factory=dict,
    )

    metadata: dict[str, Any] = field(
        default_factory=dict,
    )
    # action: dict[str, Any] | None = None


@dataclass(slots=True, frozen=True)
class ExecutionPlanDTO:
    """
    Execution plan produced by the planner.

    The plan is an immutable description of what should be
    executed.

    Runtime execution state does not belong to this DTO.
    """

    intent: IntentEnum

    mode: ExecutionModeEnum

    steps: tuple[
        ExecutionStepDTO,
        ...,
    ]

    metadata: dict[str, Any] = field(
        default_factory=dict,
    )


def serialize_plan(plan: ExecutionPlanDTO) -> dict[str, Any]:
    """
    Convert an ExecutionPlanDTO into a JSON-safe dict.

    Needed to persist the plan alongside a paused (interrupted)
    execution -- resuming it later rebuilds an identically-shaped
    compiled graph (see agentic.execution.session.ExecutionSession.
    resume()), which requires the same plan the original execution
    used, not just the checkpointed conversation/reasoning state.
    """

    return {
        "intent": plan.intent.value,
        "mode": plan.mode.value,
        "steps": [
            {
                "id": step.id,
                "agent": step.agent.value,
                "instruction": step.instruction,
                "depends_on": list(step.depends_on),
                "stage": step.stage,
                "arguments": step.arguments,
            }
            for step in plan.steps
        ],
        "metadata": plan.metadata,
    }


def deserialize_plan(data: dict[str, Any]) -> ExecutionPlanDTO:
    """
    Reconstruct an ExecutionPlanDTO from serialize_plan()'s output.
    """

    return ExecutionPlanDTO(
        intent=IntentEnum(data["intent"]),
        mode=ExecutionModeEnum(data["mode"]),
        steps=tuple(
            ExecutionStepDTO(
                id=step["id"],
                agent=AgentTypeEnum(step["agent"]),
                instruction=step["instruction"],
                depends_on=tuple(step["depends_on"]),
                stage=step["stage"],
                arguments=step["arguments"],
            )
            for step in data["steps"]
        ),
        metadata=data["metadata"],
    )


@dataclass(slots=True, frozen=True)
class PlanningResponseDTO:
    """
    Planner response.
    """

    plan: ExecutionPlanDTO
