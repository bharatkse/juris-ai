"""
A vendor's question about a message the user approved, and their answer.

Google, for one, asks before it sends an email to someone else. The question waits in the
MCP gateway (services/mcp-gateway/README.md, "Integrations"); the action stays EXECUTING
with the outcome "needs_confirmation". Only the user answers, on the approval
card: no model sees the question, and nothing answers by itself.

The answer is claimed and committed before it is passed on. From then on the
gateway alone knows how the send ended, so if its reply is lost the action reads
as unknown, and settle() asks the gateway, which sends nothing.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from adapters.observability.logger import get_logger
from agentic.tools.messaging.draft import server_of
from agentic.tools.result import OUTCOME_UNKNOWN_KEY, REFUSED_KEY, ToolResult
from application.services.approval_draft import SendRoutes
from application.services.approval_state import (
    ApprovalTimeLimits,
    approval_state,
    can_ask_gateway,
)
from application.services.base import BaseService
from application.services.hitl_resume import HitlResumeResult, HitlResumeService, result_of
from core.constants import NOT_SENT_REASON_KEY, RETRY_AT_KEY, SEND_OUTCOME_KEY, TOOL_RESULT_KEY
from core.dto.clients.connection import AnsweredDTO, ConnectionStatusDTO, QuestionDTO
from core.enums import NotSentReasonEnum, SendOutcomeEnum
from core.exceptions.approval import (
    ApprovalConversationDeletedError,
    ApprovalForbiddenError,
    ApprovalNotFoundError,
    ApprovalNotWaitingForConfirmationError,
)
from core.exceptions.mcp import ConnectionsUnavailableError, IntegrationNotAvailableError

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
    from adapters.persistence.sqlalchemy.models.approval import Approval
    from adapters.persistence.sqlalchemy.repositories.agent_action import AgentActionRepository
    from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
    from adapters.persistence.sqlalchemy.repositories.send_slot import SendSlotRepository
    from application.authorization.service import AuthorizationService
    from core.dto.approval import ApprovalStateDTO

logger = get_logger(__name__)

# The gateway's reason for a "no".
USER_DECLINED = NotSentReasonEnum.USER_DECLINED.value

# What the agent is told. Never the vendor's own text.
_ACCEPTED_TEXT = "The email was accepted for sending."
_DECLINED_TEXT = "The user decided not to send it, so it was not sent."


class Questions(Protocol):
    """The MCP gateway (adapters/clients/mcp/gateway_connections.py)."""

    async def status(self, integration: str, *, user_id: str) -> ConnectionStatusDTO: ...

    async def question(self, *, approval_id: str, user_id: str) -> QuestionDTO: ...

    async def answer(self, *, approval_id: str, user_id: str, allow: bool) -> AnsweredDTO: ...


class SendConfirmationService(BaseService):
    """``questions`` is None while the gateway is off."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        approvals: ApprovalRepository,
        actions: AgentActionRepository,
        send_slots: SendSlotRepository,
        questions: Questions | None,
        routes: SendRoutes,
        resume: HitlResumeService,
        authorization: AuthorizationService,
        reasons: dict[str, NotSentReasonEnum],
    ) -> None:
        super().__init__(session)
        self._approvals = approvals
        self._actions = actions
        self._send_slots = send_slots
        self._questions = questions
        self._routes = routes
        self._resume = resume
        self._authorization = authorization
        self._reasons = reasons

    async def show(self, *, approval_id: str, user_id: str) -> QuestionDTO:
        """
        The question as the vendor put it, or only how the send ended. Changes
        nothing: settle() stores an end.
        """

        approval, action = await self._owned(approval_id, user_id)
        state = self._state(approval, action)
        if state.send_outcome is not SendOutcomeEnum.NEEDS_CONFIRMATION:
            raise ApprovalNotWaitingForConfirmationError("There is nothing to confirm.")
        # The lock isn't held while the gateway is asked.
        await self.commit()
        return await self._gateway.question(approval_id=approval_id, user_id=user_id)

    async def answer(
        self, *, approval_id: str, user_id: str, allow: bool, roles: tuple[str, ...]
    ) -> HitlResumeResult:
        """
        Pass the user's answer on, once. "Yes" sends the email; "no" ends it and
        the conversation goes on without it.
        """

        approval, action = await self._owned(approval_id, user_id)
        action_id = action.id
        state = self._state(approval, action)
        if state.send_outcome is not SendOutcomeEnum.NEEDS_CONFIRMATION:
            raise ApprovalNotWaitingForConfirmationError("There is nothing to confirm.")

        if allow:
            # As before a first try: the role may have changed since.
            decision = await self._authorization.authorize_action(
                user_id=user_id, action=action.to_dto()
            )
            allow = decision.is_allowed

        limits = ApprovalTimeLimits.at(datetime.now(UTC))
        claimed = await self._actions.claim_confirmation(
            action_id, approval_id=approval_id, decided_after=limits.send_decided_after
        )
        await self.commit()
        if not claimed:
            raise ApprovalNotWaitingForConfirmationError("This was already answered.")

        answered: AnsweredDTO
        try:
            answered = await self._gateway.answer(
                approval_id=approval_id, user_id=user_id, allow=allow
            )
        except (ConnectionsUnavailableError, IntegrationNotAvailableError) as exc:
            if not allow:
                # The user never allowed it, and nobody can any more.
                answered = AnsweredDTO(outcome=SendOutcomeEnum.NOT_SENT.value, reason=USER_DECLINED)
            elif getattr(exc, "reached", False):
                # It may have been sent. Left as claimed: settle() finds out.
                return await self._current(approval_id, user_id)
            else:
                await self._actions.set_needs_confirmation(action_id, approval_id=approval_id)
                await self.commit()
                raise
        if not allow and answered.outcome not in (
            SendOutcomeEnum.SENT.value,
            SendOutcomeEnum.UNKNOWN.value,
        ):
            answered = replace(
                answered, outcome=SendOutcomeEnum.NOT_SENT.value, reason=USER_DECLINED
            )
        return await self._store(approval_id, user_id, answered, roles=roles)

    async def settle(
        self, *, approval_id: str, user_id: str, roles: tuple[str, ...]
    ) -> HitlResumeResult | None:
        """
        For a retry of a send from the user's own account whose end isn't stored:
        ask the gateway and store what it says. Never sends. None: this isn't
        such a send, and the retry goes its usual way.
        """

        approval, action = await self._owned(approval_id, user_id)
        outcome = self._state(approval, action).send_outcome
        waiting = outcome is SendOutcomeEnum.NEEDS_CONFIRMATION
        if not waiting and not can_ask_gateway(
            action=action,
            send_outcome=outcome,
            connection_id=approval.connection_id,
            decided_at=approval.decided_at,
            limits=ApprovalTimeLimits.at(datetime.now(UTC)),
        ):
            return None
        action_id, connection_id = action.id, approval.connection_id
        tool_name = action.tool_name or ""
        await self.commit()

        found = await self._gateway.question(approval_id=approval_id, user_id=user_id)
        if found.outcome == SendOutcomeEnum.NEEDS_CONFIRMATION.value and found.text:
            if not waiting:
                await self._actions.set_needs_confirmation(action_id, approval_id=approval_id)
                await self.commit()
            return await self._current(approval_id, user_id)
        reason = None
        if found.outcome != SendOutcomeEnum.SENT.value:
            reason = await self._why_withdrawn(tool_name, user_id, connection_id)
        if found.outcome == SendOutcomeEnum.NEEDS_CONFIRMATION.value:
            # Withdrawn or too old, and the claim is about to be released.
            found = QuestionDTO(outcome=SendOutcomeEnum.NOT_SENT.value)
        return await self._store(
            approval_id,
            user_id,
            AnsweredDTO(outcome=found.outcome),
            roles=roles,
            not_sent_reason=reason,
        )

    async def _store(
        self,
        approval_id: str,
        user_id: str,
        answered: AnsweredDTO,
        *,
        roles: tuple[str, ...],
        not_sent_reason: NotSentReasonEnum | None = None,
    ) -> HitlResumeResult:
        approval, action = await self._owned(approval_id, user_id)
        action_id, tool_name = action.id, action.tool_name or ""
        reason = not_sent_reason or self._reasons.get(answered.reason or "")
        declined = answered.reason == USER_DECLINED

        if answered.outcome == SendOutcomeEnum.NEEDS_CONFIRMATION.value:
            # A check failed before the email went out; the question is still open.
            await self._actions.set_needs_confirmation(
                action_id, approval_id=approval_id, reason=reason, retry_at=answered.retry_at
            )
            await self.commit()
            return await self._current(approval_id, user_id)

        if answered.outcome == SendOutcomeEnum.NOT_SENT.value and not declined:
            stored = await self._actions.set_confirmed(
                action_id,
                approval_id=approval_id,
                result={
                    "error": "not_sent",
                    SEND_OUTCOME_KEY: SendOutcomeEnum.NOT_SENT.value,
                    NOT_SENT_REASON_KEY: reason.value if reason is not None else None,
                    RETRY_AT_KEY: (
                        answered.retry_at.isoformat() if answered.retry_at is not None else None
                    ),
                },
            )
            if stored:
                await self._send_slots.give_back(action_id)
            await self.commit()
            return await self._current(approval_id, user_id)

        sent = answered.outcome == SendOutcomeEnum.SENT.value
        outcome = (
            SendOutcomeEnum.SENT
            if sent
            else SendOutcomeEnum.REFUSED
            if declined
            else SendOutcomeEnum.UNKNOWN
        )
        metadata: dict[str, Any] = (
            {} if sent else {REFUSED_KEY: True} if declined else {OUTCOME_UNKNOWN_KEY: True}
        )
        stored = await self._actions.set_confirmed(
            action_id,
            approval_id=approval_id,
            result={
                TOOL_RESULT_KEY: ToolResult(
                    tool_name=tool_name,
                    success=sent,
                    content=_ACCEPTED_TEXT if sent else "",
                    execution_metadata=metadata,
                    error=(
                        None
                        if sent
                        else (
                            _DECLINED_TEXT
                            if declined
                            else f"The outcome of tool '{tool_name}' is unknown."
                        )
                    ),
                ).to_dict(),
                SEND_OUTCOME_KEY: outcome.value,
                **({NOT_SENT_REASON_KEY: USER_DECLINED} if declined else {}),
            },
        )
        if stored and declined:
            await self._send_slots.give_back(action_id)
        decision_type, decided_at = approval.decision_type, approval.decided_at
        edited_payload = approval.edited_payload
        await self.commit()
        logger.info(
            "An email's confirmation ended.",
            extra={"approval_id": approval_id, "send_outcome": outcome.value},
        )
        # Its call has a stored result now, so this only goes on with the conversation.
        resumed = await self._resume.resume_after_decision(
            approval_id=approval_id,
            agent_action_id=action_id,
            decision_type=decision_type,
            decided_at=decided_at,
            roles=roles,
            edited_payload=edited_payload,
        )
        return (
            replace(resumed, not_sent_reason=NotSentReasonEnum.USER_DECLINED)
            if declined
            else resumed
        )

    async def _why_withdrawn(
        self, tool_name: str, user_id: str, connection_id: str | None
    ) -> NotSentReasonEnum | None:
        route = self._routes(server_of(tool_name) or "")
        if route is None or route.integration is None:
            return None
        try:
            status = await self._gateway.status(route.integration, user_id=user_id)
            connection = status.connection
        except (ConnectionsUnavailableError, IntegrationNotAvailableError):
            return None
        if connection is None or not connection.active:
            return NotSentReasonEnum.CONNECTION_ENDED
        if connection.id != connection_id:
            return NotSentReasonEnum.CONNECTION_CHANGED
        return None

    @property
    def _gateway(self) -> Questions:
        if self._questions is None:
            raise IntegrationNotAvailableError
        return self._questions

    async def _current(self, approval_id: str, user_id: str) -> HitlResumeResult:
        return result_of(self._state(*await self._owned(approval_id, user_id)))

    async def _owned(self, approval_id: str, user_id: str) -> tuple[Approval, AgentAction]:
        found = await self._approvals.get_with_action(approval_id)
        if found is None:
            raise ApprovalNotFoundError("Approval request was not found.")
        if found[0].requested_by != user_id:
            raise ApprovalForbiddenError("Not permitted to act on this approval request.")
        if not await self._approvals.lock_active_conversation(approval_id):
            raise ApprovalConversationDeletedError(
                "This conversation was deleted, so its approvals can't be resumed."
            )
        return found

    @staticmethod
    def _state(approval: Approval, action: AgentAction) -> ApprovalStateDTO:
        return approval_state(
            status=approval.status,
            decision_type=approval.decision_type,
            decided_at=approval.decided_at,
            action=action,
            limits=ApprovalTimeLimits.at(datetime.now(UTC)),
            connection_id=approval.connection_id,
        )
