"""
Agent action data transfer objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.dto.authorization import AuthorizationRequestDTO
from core.enums import ActionTypeEnum, ActorTypeEnum, AgentActionStatusEnum

# Key of the originating message ID in a paused action's LangGraph
# interrupt payload. Persisted in checkpoints, so it keeps its pre-rename
# spelling: old checkpoints must still rebuild (rename plan decision 5).
INTERRUPT_MESSAGE_ID_KEY = "conversation_event_id"


@dataclass(frozen=True, slots=True)
class ProposalAnswer:
    """
    Which proposal a decision was made on, and what the user made of it. The
    paused step takes a decision only for the proposal it names.
    """

    # The step's n-th gated call; None for an action stored before it was kept.
    number: int | None
    # core.utils.canonical_json.call_hash() of the call as the agent proposed it.
    call_hash: str
    # What the user changed it to; None when approved as proposed.
    edited_to: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "call_hash": self.call_hash,
            "edited_to": self.edited_to,
        }


@dataclass(frozen=True, slots=True)
class SentCallDTO:
    """A gated call that was made. Holds recipients and message text."""

    tool_name: str
    proposed: dict[str, Any]
    # As it went out, with the user's edits.
    sent: dict[str, Any]
    # False: it may have gone out, but nothing confirmed it.
    confirmed: bool


@dataclass(frozen=True, slots=True)
class AgentActionRequestDTO:
    """
    Represents a concrete executable action proposed by an agent
    during execution.

    This DTO describes the concrete action the agent has reasoned
    should be performed.

    It does not:
    - authorize the action,
    - grant human approval,
    - execute the action,
    - persist the action.

    The ActionWorkflowService is responsible for processing this
    proposed action through persistence, authorization, and approval
    policy.
    """

    execution_id: str
    thread_id: str
    message_id: str

    agent_id: str
    action_type: ActionTypeEnum

    actor_type: ActorTypeEnum = ActorTypeEnum.USER

    tool_name: str | None = None
    target_agent_id: str | None = None

    resource_type: str | None = None
    resource_id: str | None = None

    parameters: dict[str, Any] = field(
        default_factory=dict,
    )

    reason: str = ""

    # For a call that waits for approval: which gated call of its step it is.
    proposal_number: int | None = None

    def to_authorization_request(
        self,
        *,
        user_id: str,
    ) -> AuthorizationRequestDTO:
        """
        Convert this concrete action into an authorization request.

        Authorization is evaluated from the concrete action rather
        than from the agent's reasoning or original user message.
        """

        return AuthorizationRequestDTO(
            user_id=user_id,
            agent_id=self.agent_id,
            tool_name=self.tool_name,
            action_type=self.action_type,
            resource_id=self.resource_id,
        )

    @property
    def is_agent_call(self) -> bool:
        """
        Return whether this action targets another agent.
        """

        return self.action_type == ActionTypeEnum.AGENT_CALL or self.target_agent_id is not None

    @property
    def is_tool_action(self) -> bool:
        """
        Return whether this action targets a tool.
        """

        return self.tool_name is not None and not self.is_agent_call


@dataclass(frozen=True, slots=True)
class AgentActionResponseDTO:
    """
    Represents a persisted executable agent action.

    This DTO contains the persisted action state required by:
    - authorization,
    - approval,
    - execution,
    - audit,
    - resume flows.
    """

    action_id: str

    execution_id: str
    thread_id: str
    message_id: str

    agent_id: str
    action_type: ActionTypeEnum
    actor_type: ActorTypeEnum

    tool_name: str | None
    target_agent_id: str | None

    resource_type: str | None
    resource_id: str | None

    parameters: dict[str, Any]

    reason: str

    status: AgentActionStatusEnum

    fingerprint: str

    def to_authorization_request(
        self,
        *,
        user_id: str,
    ) -> AuthorizationRequestDTO:
        """
        Convert the persisted concrete action into an
        authorization request.

        This is only a DTO transformation.

        Authorization itself remains owned by the
        authorization layer.
        """

        return AuthorizationRequestDTO(
            user_id=user_id,
            agent_id=self.agent_id,
            tool_name=self.tool_name,
            action_type=self.action_type,
            resource_id=self.resource_id,
        )

    @property
    def is_agent_call(self) -> bool:
        """
        Return whether this action targets another agent.
        """

        return self.action_type == ActionTypeEnum.AGENT_CALL or self.target_agent_id is not None

    @property
    def is_tool_action(self) -> bool:
        """
        Return whether this action targets a tool.
        """

        return self.tool_name is not None and not self.is_agent_call

    @property
    def is_pending_approval(self) -> bool:
        """
        Return whether this action is waiting for human approval.
        """

        return self.status == AgentActionStatusEnum.PENDING_APPROVAL

    @property
    def is_approved(self) -> bool:
        """
        Return whether this action has been approved.
        """

        return self.status == AgentActionStatusEnum.APPROVED

    @property
    def is_terminal(self) -> bool:
        """
        Return whether the action has reached a terminal state.
        """

        return self.status in {
            AgentActionStatusEnum.COMPLETED,
            AgentActionStatusEnum.FAILED,
            AgentActionStatusEnum.REJECTED,
            AgentActionStatusEnum.EXPIRED,
        }
