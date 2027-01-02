"""
Resume a LangGraph execution after a human HITL decision.

This is the second half of the human-approval loop that
ActionWorkflowService/ApprovalLifecyclePolicy only start: something
must actually execute the approved action and continue the paused
agent turn, or the approval has no observable effect. See
agentic.execution.session.ExecutionSession._extract_interrupted_action()
and agentic.agents.runtime.continuation.AgentContinuationService.
_execute_gated_tool() for the pausing half this resumes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.agent_action import (
    AgentActionRepository,
)
from adapters.persistence.sqlalchemy.repositories.send_slot import (
    LimitReached,
    SendLimits,
    SendSlotRepository,
)
from agentic.tools.messaging.describe import MAY_BE_SENT_SENTENCE, SENT_SENTENCE
from agentic.tools.result import (
    NEEDS_CONFIRMATION_KEY,
    NOT_SENT_KEY,
    OUTCOME_UNKNOWN_KEY,
    REFUSED_KEY,
    ToolResult,
)
from application.authorization.approval_lifecycle.verifier import approved_parameters
from application.services.approval_state import ApprovalTimeLimits, approval_state
from application.services.base import BaseService
from application.services.message import answer_status, citations_payload
from config.settings import get_settings
from core.constants import (
    NOT_SENT_REASON_KEY,
    RESUMED_ACTION_KEY,
    RETRY_AT_KEY,
    SEND_OUTCOME_KEY,
    SEND_REPORTED_KEY,
    TOOL_RESULT_KEY,
)
from core.dto.agent_action import ProposalAnswer
from core.dto.approval import ApprovalStateDTO
from core.dto.planning import deserialize_plan
from core.enums import (
    AgentActionStatusEnum,
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    MessageRoleEnum,
    NotSentReasonEnum,
    SendOutcomeEnum,
)
from core.exceptions.agent_action import AgentActionError
from core.exceptions.approval import (
    ApprovalConversationDeletedError,
    ApprovalError,
    ApprovalOutcomeUnknownError,
    ApprovalResumeInProgressError,
    ApprovalResumeNotAllowedError,
    ApprovalSendExpiredError,
)
from core.exceptions.httpx import ConversationDeletedError
from core.exceptions.registry import ToolNotFoundError
from core.request_context import current_request_context
from core.runtime_config import current_runtime_config
from core.usage import usage_tally
from core.utils.canonical_json import call_hash

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
    from agentic.orchestration.orchestrator import AIOrchestrator
    from application.authorization.service import AuthorizationService
    from application.services.action_workflow import ActionWorkflowService
    from application.services.compliance_log import ComplianceLogService
    from application.services.message import MessageService
    from application.services.token_quota import TokenQuotaService
    from application.services.user_memory_extraction import MemoryExtractionScheduler
    from core.dto.approval import ApprovalResponseDTO
    from core.quota import QuotaWindowStatus

logger = get_logger(__name__)

_RESUMABLE_DECISIONS = {
    ApprovalDecisionEnum.APPROVE: ApprovalStatusEnum.APPROVED,
    ApprovalDecisionEnum.REJECT: ApprovalStatusEnum.REJECTED,
    ApprovalDecisionEnum.EDIT: ApprovalStatusEnum.EDITED,
}


def _outcome_of(tool_result: ToolResult) -> SendOutcomeEnum:
    """What a fresh call's result proves. Without a clear cause: unknown."""

    marks = tool_result.execution_metadata
    if marks.get(OUTCOME_UNKNOWN_KEY):
        return SendOutcomeEnum.UNKNOWN
    if tool_result.success:
        return SendOutcomeEnum.SENT
    if marks.get(NEEDS_CONFIRMATION_KEY):
        return SendOutcomeEnum.NEEDS_CONFIRMATION
    if marks.get(NOT_SENT_KEY):
        return SendOutcomeEnum.NOT_SENT
    if marks.get(REFUSED_KEY):
        return SendOutcomeEnum.REFUSED
    return SendOutcomeEnum.UNKNOWN


def _bind_turn(*, turn_id: str, conversation_id: str) -> None:
    """Attribute this request's LLM calls to the resumed turn and its conversation."""

    context = current_request_context()
    if context is not None:
        context.turn_id = turn_id
        context.conversation_id = conversation_id


@dataclass(frozen=True, slots=True)
class HitlResumeResult:
    status: HitlResumeStatusEnum
    # What happened to the approved message; None for a rejection.
    send_outcome: SendOutcomeEnum | None = None
    # Whether retry() would accept this approval.
    can_retry: bool = False
    # Why the message was held back, and when a retry can work.
    not_sent_reason: NotSentReasonEnum | None = None
    retry_at: datetime | None = None
    # Whether the message can be reviewed again with a new approval.
    can_renew: bool = False
    # False: another request holds the action or finished it, so this one did
    # nothing.
    claimed: bool = True
    # As on a chat turn: set when the resumed turn left a quota window at
    # 80% or more (the read before it plus its own counted tokens).
    usage_warning: QuotaWindowStatus | None = None


def result_of(state: ApprovalStateDTO) -> HitlResumeResult:
    return HitlResumeResult(
        status=state.resume_status or HitlResumeStatusEnum.NOT_RESUMED,
        send_outcome=state.send_outcome,
        can_retry=state.can_retry,
        not_sent_reason=state.not_sent_reason,
        retry_at=state.retry_at,
        can_renew=state.can_renew,
    )


def _answered_proposal(
    action: AgentAction, edited_payload: Mapping[str, Any] | None
) -> ProposalAnswer:
    """Read from the stored action: it, not the agent, says what was decided and sent."""

    proposed = action.parameters
    final = approved_parameters(proposed=proposed, edited_payload=edited_payload)
    return ProposalAnswer(
        number=action.proposal_number,
        call_hash=call_hash(action.tool_name or "", proposed),
        edited_to=final if final != proposed else None,
    )


class _ApprovedCallNotSentError(Exception):
    """The approved call never reached its tool; the approval is still unused."""

    def __init__(self, reason: str | None = None, retry_at: str | None = None) -> None:
        super().__init__()
        # A NotSentReasonEnum value, when it was held back on purpose, and when
        # a retry can work (ISO).
        self.reason = reason
        self.retry_at = retry_at


class _ApprovedCallNeedsConfirmationError(Exception):
    """Nothing was sent: Google asks the user first (SendConfirmationService)."""


class _ApprovedCallNotRecordedError(Exception):
    """The approved call was made, but its result could not be stored."""


class HitlResumeService(BaseService):
    """
    Executes an approved gated tool call for real and resumes the
    paused LangGraph execution with the result, or resumes it with a
    rejection so the agent can respond gracefully instead of leaving
    the conversation stuck.

    Responsibilities:
    - reconstruct the paused execution's plan,
    - run an approved (or edited) gated call once, with the approved
      parameters, and store its result on the AgentAction before the
      graph resumes, so a retry reuses it instead of sending twice,
    - resume the graph via AIOrchestrator.resume(),
    - persist the resulting answer as a new ASSISTANT message, with a fixed
      sentence when it doesn't say that the message was, or may have been, sent,
    - record the outcome on the AgentAction row, including a failed
      resume (status FAILED), from which approval_state() works out what
      the user is shown,
    - retry a failed or interrupted resume on the owner's request
      (retry()).

    It does not:
    - evaluate approval policy,
    - process the human decision itself (ApprovalLifecycleService
      owns that; this runs AFTER the decision is committed).
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        agent_action_repository: AgentActionRepository,
        message_service: MessageService,
        orchestrator: AIOrchestrator,
        action_workflow_service: ActionWorkflowService,
        authorization_service: AuthorizationService,
        token_quota: TokenQuotaService,
        send_slots: SendSlotRepository,
        memory_extraction_scheduler: MemoryExtractionScheduler | None = None,
        compliance_log_service: ComplianceLogService | None = None,
    ) -> None:
        super().__init__(session)
        # Writes RESPONSE_RETURNED for the resumed answer, in the resume's
        # transaction (chat.turn_lifecycle, MSG-5). Optional so the service
        # still builds without it (api.dependencies.hitl_resume provides it).
        self._compliance_log_service = compliance_log_service
        self._authorization_service = authorization_service
        self._token_quota = token_quota
        self._send_slots = send_slots
        self._agent_action_repository = agent_action_repository
        self._message_service = message_service
        self._orchestrator = orchestrator
        self._action_workflow_service = action_workflow_service
        # Optional so the service works with user memory not wired
        # (api.dependencies.hitl_resume provides it).
        self._memory_extraction_scheduler = memory_extraction_scheduler

    async def rollback(self) -> None:
        """Never raises: the connection it would roll back may be gone."""

        try:
            await super().rollback()
        except Exception:
            logger.warning("Rolling back a lost database connection failed.", exc_info=True)
            await self._session.invalidate()

    async def resume_after_decision(
        self,
        *,
        approval_id: str,
        agent_action_id: str,
        decision_type: ApprovalDecisionEnum | None,
        decided_at: datetime | None,
        roles: tuple[str, ...],
        edited_payload: dict[str, Any] | None = None,
        take_over_stale: bool = False,
    ) -> HitlResumeResult:
        """
        Resume the execution paused by agent_action_id's gated tool
        call, using the decision ApprovalLifecycleService has already
        committed (this runs strictly after that -- see
        api/v1/endpoints/approval.py).

        APPROVE runs the call as proposed; EDIT runs it with
        edited_payload applied over the proposal (the edit is the
        reviewer's approval of the changed draft); REJECT runs nothing.

        Never raises: the decision is already committed, so a failure
        here must not make it appear to have failed. Any failure rolls
        back only this method's own writes, is logged, is recorded on
        the AgentAction (status FAILED, result {"error": <type>,
        "approval_id": ...}) in a separate transaction, and is reported
        to the caller as FAILED. Nothing retries it automatically.

        The result says separately how the conversation went (status) and what
        happened to the approved message (send_outcome). A call that proves
        it was not sent stores no result and leaves the graph paused, so
        retry() can still make it within HITL_SEND_WINDOW_HOURS. One without
        a confirmed result is "unknown", also when what follows it fails, and
        is never made again. A call is given approved_send_limit_s to finish.

        Replay safety: the approved call's result is committed on the
        AgentAction before the graph resumes. A later failure (graph,
        event write) leaves it there, so retry() reuses the stored result
        instead of running the call again; and a thread whose graph
        already finished returns its final state unchanged on resume.

        decision_type None (a still-pending approval) is not resumed:
        returns NOT_RESUMED without touching the session.

        Token quota: not checked (the turn started before the approval and
        is allowed to finish), but a completed resume carries
        usage_warning like a chat turn: the user's windows read before the
        resumed run (roles: the user's roles, for their limits) plus the
        run's own counted tokens.

        Concurrency: the resume first claims the action (an atomic
        conditional UPDATE to EXECUTING, committed at once), so of two
        overlapping resumes of the same action -- the decision and a
        retry, or two retries, in any workers -- only one runs the call
        and the graph. The other returns the action's current state without
        touching anything. The claim also refuses a call that may have been
        made before, or that was approved too long ago. One left EXECUTING
        by a worker that stopped is taken over only with take_over_stale,
        and only when nothing is left to send
        (AgentActionRepository.claim_resume()).
        """

        if decision_type not in _RESUMABLE_DECISIONS:
            return HitlResumeResult(status=HitlResumeStatusEnum.NOT_RESUMED)

        approved = decision_type in (
            ApprovalDecisionEnum.APPROVE,
            ApprovalDecisionEnum.EDIT,
        )
        status = _RESUMABLE_DECISIONS[decision_type]
        limits = ApprovalTimeLimits.at(datetime.now(UTC))

        def shown(action: AgentAction) -> ApprovalStateDTO:
            return approval_state(
                status=status,
                decision_type=decision_type,
                decided_at=decided_at,
                action=action,
                limits=ApprovalTimeLimits.at(datetime.now(UTC)),
            )

        def unrecorded(send_outcome: SendOutcomeEnum) -> HitlResumeResult:
            """The database doesn't say how it ended, so a retry would be refused."""

            return HitlResumeResult(
                status=HitlResumeStatusEnum.FAILED,
                send_outcome=send_outcome if approved else None,
            )

        # Set once the approved call has a stored result.
        send_outcome = SendOutcomeEnum.UNKNOWN

        try:
            claimed = await self._agent_action_repository.claim_resume(
                agent_action_id,
                approval_id=approval_id,
                decided_after=limits.send_decided_after,
                stale_before=limits.stale_before if take_over_stale else None,
            )
            held_back = (
                await self._hold_back(claimed.user_id, agent_action_id, approval_id)
                if claimed is not None and approved and not claimed.has_result
                else None
            )
            await self.commit()
        except Exception:
            await self.rollback()
            logger.exception(
                "Could not claim the action for resuming.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )
            return await self._read_state(agent_action_id, shown) or unrecorded(send_outcome)

        if held_back is not None:
            return await self._read_state(agent_action_id, shown) or HitlResumeResult(
                status=HitlResumeStatusEnum.FAILED,
                send_outcome=SendOutcomeEnum.NOT_SENT,
                not_sent_reason=held_back.reason,
                retry_at=held_back.retry_at,
            )

        if claimed is None:
            logger.info(
                "Not resuming: the action is already being resumed or has finished.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )
            return replace(
                await self._read_state(agent_action_id, shown)
                or HitlResumeResult(status=HitlResumeStatusEnum.IN_PROGRESS),
                claimed=False,
            )

        try:
            # Fresh: retry() loaded it before the claim, and another request
            # may have sent and stored its result in between.
            agent_action = await self._agent_action_repository.get(
                agent_action_id,
                fresh=True,
            )

            if agent_action is None:
                raise AgentActionError("Cannot resume: the approval's action was not found.")

            if agent_action.plan_snapshot is None:
                raise AgentActionError(
                    "Cannot resume: the action has no plan_snapshot -- it wasn't "
                    "created from a paused (interrupted) execution.",
                )

            plan = deserialize_plan(agent_action.plan_snapshot)

            originating_message = await self._message_service.get_by_id(
                message_id=agent_action.message_id,
            )

            if originating_message is None:
                raise AgentActionError(
                    "Cannot resume: originating message not found.",
                )

            tool_result = (
                await self._approved_tool_result(
                    agent_action=agent_action,
                    approval_id=approval_id,
                    edited_payload=edited_payload,
                )
                if approved
                else None
            )
            send_outcome = shown(agent_action).send_outcome or send_outcome

            # The resumed turn's answer message is keyed by a fresh id (see
            # the message below); its LLM calls stay on the original turn
            # (bound below), so the query's token usage sums both runs.
            resume_request_id = uuid4()
            user_id = agent_action.user_id

            # chat.turn_lifecycle: the resumed run carries the paused
            # run's execution id and originating message id (R24), and its
            # answer is stored with citations plus RESPONSE_RETURNED (MSG-5).
            turn_lifecycle = current_runtime_config().chat_turn_lifecycle
            run_ids: dict[str, str] = (
                {
                    "execution_id": agent_action.execution_id,
                    "message_id": agent_action.message_id,
                }
                if turn_lifecycle
                else {}
            )

            # Its LLM calls are recorded (llm_call_token_usage) and count
            # toward the user's quota as they are made, under the original
            # turn and conversation. The quota is not checked again: the
            # turn started before the approval and is allowed to finish.
            # The read is the base of the resumed turn's usage_warning.
            quota = await self._token_quota.read(user_id=str(user_id), roles=roles)
            _bind_turn(
                turn_id=str(originating_message.request_id),
                conversation_id=str(originating_message.conversation_id),
            )
            proposal = _answered_proposal(agent_action, edited_payload)
            with usage_tally() as tally:
                response = await self._orchestrator.resume(
                    thread_id=agent_action.thread_id,
                    user_id=user_id,
                    conversation_id=originating_message.conversation_id,
                    plan=plan,
                    approved=approved,
                    tool_result=tool_result,
                    proposal=proposal,
                    action_workflow_service=self._action_workflow_service,
                    **run_ids,
                )

            metadata: dict[str, Any] = {
                RESUMED_ACTION_KEY: agent_action.id,
                **response.metadata.model_dump(
                    mode="json", include={"completeness", "generations"}
                ),
            }

            if response.approval is not None:
                # The resumed turn proposed another gated action; its
                # approval is recorded the same way ChatService records
                # a turn's first one.
                metadata["approval"] = response.approval.model_dump(mode="json")

            parity: dict[str, Any] = (
                {
                    "citations": citations_payload(
                        citations=response.citations,
                        sources=response.sources,
                    ),
                }
                if turn_lifecycle
                else {}
            )

            content = response.content
            sentence = (
                await self._send_sentence(agent_action, send_outcome, edited_payload)
                if approved and proposal.call_hash not in response.reported_calls
                else None
            )
            if sentence is not None:
                content = f"{sentence}\n\n{content}"
                metadata[SEND_REPORTED_KEY] = True

            # Locked until the commit below, which nothing slow comes before.
            if not await self._agent_action_repository.lock_active_conversation(agent_action_id):
                raise ConversationDeletedError

            resumed_message = await self._message_service.create(
                conversation_id=originating_message.conversation_id,
                # A fresh UUID, NOT the original request's -- the
                # original request_id already produced an ASSISTANT
                # message (the "pending approval" placeholder created by
                # ChatService.chat() before this resume ever runs), and
                # the messages table enforces at most one message per
                # (conversation_id, request_id, role)
                # (uq_messages_request_role -- see
                # Message's docstring). Reusing the original
                # request_id here violated that constraint on every
                # real approve/reject resume -- found building the HITL
                # approve-flow E2E test (tests/e2e/
                # test_hitl_approval_flow.py), the first thing to
                # exercise this path against the real constraint. A
                # resumed turn is logically its own message, triggered by
                # the approval decision rather than a new inbound HTTP
                # request, so it earns its own request_id rather than
                # borrowing one that's already spoken for.
                request_id=resume_request_id,
                parent_message_id=originating_message.id,
                role=MessageRoleEnum.ASSISTANT,
                content=content,
                metadata=metadata,
                status=answer_status(response),
                **parity,
            )

            if turn_lifecycle and self._compliance_log_service is not None:
                await self._compliance_log_service.record_response_returned(
                    request_id=resume_request_id,
                    user_id=str(user_id),
                    tenant_id=str(user_id),
                    conversation_id=str(originating_message.conversation_id),
                    message_id=str(resumed_message.id),
                    content=content,
                    citation_count=len(response.citations),
                    action_required=response.action is not None,
                )

            agent_action.status = (
                AgentActionStatusEnum.COMPLETED if approved else AgentActionStatusEnum.REJECTED
            )
            agent_action.result = {
                **(agent_action.result or {}),
                "content": content,
                **({SEND_REPORTED_KEY: True} if sentence is not None else {}),
            }
            agent_action.executed_at = datetime.now(UTC)

            conversation_id = originating_message.conversation_id

            await self.commit()

        except ConversationDeletedError:
            await self.rollback()

            logger.info(
                "The conversation was deleted during a resume; it doesn't continue.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )

            return await self._record_conversation_deleted(
                agent_action_id=agent_action_id, approved=approved, shown=shown
            ) or unrecorded(send_outcome)

        except _ApprovedCallNeedsConfirmationError:
            await self.rollback()
            try:
                # The send's place in the limits is kept while it waits.
                await self._agent_action_repository.set_needs_confirmation(
                    agent_action_id, approval_id=approval_id
                )
                await self.commit()
            except Exception:
                # It then reads as unknown, and a retry asks the gateway.
                await self.rollback()
                logger.exception(
                    "Could not store that an email waits for its confirmation.",
                    extra={"approval_id": approval_id, "agent_action_id": agent_action_id},
                )
            return await self._read_state(agent_action_id, shown) or unrecorded(
                SendOutcomeEnum.UNKNOWN
            )

        except _ApprovedCallNotSentError as exc:
            await self.rollback()

            logger.warning(
                "The approved call was not sent; the approval can be resumed again.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )

            return await self._record_failure(
                approval_id=approval_id,
                agent_action_id=agent_action_id,
                approved=approved,
                error="not_sent",
                not_sent_reason=exc.reason,
                retry_at=exc.retry_at,
                shown=shown,
            ) or unrecorded(SendOutcomeEnum.UNKNOWN)

        except _ApprovedCallNotRecordedError:
            await self.rollback()

            # The action stays EXECUTING with no result, which nothing claims
            # and which reads as unknown.
            logger.exception(
                "An approved call was made, but its result could not be stored.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )
            await self._report_without_answer(
                agent_action_id, SendOutcomeEnum.UNKNOWN, edited_payload
            )

            return unrecorded(SendOutcomeEnum.UNKNOWN)

        except Exception as exc:
            # The rollback expires every ORM instance loaded on this
            # session, including agent_action; reading its attributes
            # afterwards would lazy-load outside the async context
            # (MissingGreenlet). Only the method's own arguments are
            # used from here on, and the action is re-fetched.
            await self.rollback()

            logger.exception(
                "Failed to resume execution after HITL decision -- the "
                "decision is committed, but the conversation was not "
                "updated.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )

            failed = await self._record_failure(
                approval_id=approval_id,
                agent_action_id=agent_action_id,
                approved=approved,
                error=type(exc).__name__,
                shown=shown,
            )
            if failed is not None and failed.send_outcome is not None:
                await self._report_without_answer(
                    agent_action_id, failed.send_outcome, edited_payload
                )
            return failed or unrecorded(send_outcome)

        else:
            # After the commit, like ChatService: the extractor only ever
            # sees a finished turn. A resume adds no new USER message, so
            # this usually finds nothing new and does nothing; it matters
            # when the run scheduled by the paused chat turn was skipped
            # because another was already in flight for the conversation.
            # Fire-and-forget; it re-checks consent and the conversation
            # switch itself and never raises.
            if self._memory_extraction_scheduler is not None:
                self._memory_extraction_scheduler.schedule(
                    user_id=user_id,
                    conversation_id=conversation_id,
                )

            logger.info(
                "Resumed execution after HITL decision.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                    "approved": approved,
                },
            )

            return HitlResumeResult(
                status=HitlResumeStatusEnum.COMPLETED,
                send_outcome=send_outcome if approved else None,
                usage_warning=self._token_quota.turn_warning(
                    start=quota, turn_tokens=tally.quota_tokens, user_id=str(user_id)
                ),
            )

    async def retry(
        self,
        *,
        approval: ApprovalResponseDTO,
        roles: tuple[str, ...],
    ) -> HitlResumeResult:
        """
        Re-run the resume for a decided approval whose conversation is
        stuck: the resume failed, the approved call could not be sent, or the
        process stopped on the way (see approval_state()).

        Refused with 409, and nothing is sent:
        - ApprovalConversationDeletedError: the conversation was deleted,
        - ApprovalOutcomeUnknownError: the message may already have been sent,
        - ApprovalResumeInProgressError: another request is resuming it, or
          may still be sending,
        - ApprovalSendExpiredError: it was never sent, and was approved
          longer ago than HITL_SEND_WINDOW_HOURS,
        - ApprovalResumeNotAllowedError: undecided, or already finished.

        Finishing a conversation after a stored result, or after a rejection,
        sends nothing and has no time limit. The caller has already checked
        that the approval belongs to the user
        (ApprovalLifecycleService.get(user_id=...)).
        """

        if approval.decision_type not in _RESUMABLE_DECISIONS:
            raise ApprovalResumeNotAllowedError(
                "Approval has not been decided, so there is nothing to resume.",
            )

        agent_action = await self._agent_action_repository.get(
            approval.agent_action_id,
        )

        if agent_action is None:
            raise ApprovalResumeNotAllowedError("This approval has no action to resume.")

        # Locked until claim_resume(), which checks again, commits.
        if not await self._agent_action_repository.lock_active_conversation(agent_action.id):
            raise ApprovalConversationDeletedError(
                "This conversation was deleted, so its approvals can't be resumed.",
            )

        state = approval_state(
            status=approval.status,
            decision_type=approval.decision_type,
            decided_at=approval.decided_at,
            action=agent_action,
            limits=ApprovalTimeLimits.at(datetime.now(UTC)),
        )
        if not state.can_retry:
            raise self.refusal(state.resume_status, state.send_outcome)

        logger.info(
            "Retrying resume after HITL decision.",
            extra={
                "operation": "retry_resume",
                "approval_id": approval.approval_id,
                "agent_action_id": approval.agent_action_id,
                "action_status": agent_action.status.value,
            },
        )

        result = await self.resume_after_decision(
            approval_id=approval.approval_id,
            agent_action_id=approval.agent_action_id,
            decision_type=approval.decision_type,
            decided_at=approval.decided_at,
            roles=roles,
            edited_payload=approval.edited_payload,
            take_over_stale=True,
        )

        if not result.claimed:
            # Still retryable: the other request ended between the two reads.
            raise self.refusal(
                HitlResumeStatusEnum.IN_PROGRESS if result.can_retry else result.status,
                result.send_outcome,
            )

        return result

    @staticmethod
    def refusal(
        resume_status: HitlResumeStatusEnum | None, send_outcome: SendOutcomeEnum | None
    ) -> ApprovalError:
        """Why a retry is not possible in this state."""

        if send_outcome is SendOutcomeEnum.UNKNOWN:
            return ApprovalOutcomeUnknownError(
                "The approved message may already have been sent, so it is not sent again. "
                "Check whether it arrived.",
            )
        if (
            resume_status is HitlResumeStatusEnum.IN_PROGRESS
            or send_outcome is SendOutcomeEnum.NEEDS_CONFIRMATION
        ):
            return ApprovalResumeInProgressError(
                "This approval is already being carried out. Try again later.",
            )
        if send_outcome is SendOutcomeEnum.NOT_SENT:
            return ApprovalSendExpiredError(
                "The message was not sent, and its approval is too old to send it now. "
                "Ask for it again.",
            )
        return ApprovalResumeNotAllowedError("This approval's action has already been resumed.")

    async def _read_state(
        self, agent_action_id: str, shown: Callable[[AgentAction], ApprovalStateDTO]
    ) -> HitlResumeResult | None:
        """The action as the database has it now, or None if that can't be read."""

        try:
            agent_action = await self._agent_action_repository.get(agent_action_id, fresh=True)
        except Exception:
            await self.rollback()
            logger.exception(
                "Could not read the action's state.", extra={"agent_action_id": agent_action_id}
            )
            return None
        return result_of(shown(agent_action)) if agent_action is not None else None

    async def _hold_back(
        self, user_id: str, agent_action_id: str, approval_id: str
    ) -> LimitReached | None:
        """
        Take a slot for the send just claimed, or undo the claim in the same
        transaction: with a limit reached, or when the sends can't be counted.
        """

        settings = get_settings().send_limits
        try:
            held_back = await self._send_slots.take(
                agent_action_id=agent_action_id,
                user_id=user_id,
                limits=SendLimits(
                    user_per_hour=settings.SEND_LIMIT_USER_PER_HOUR,
                    user_per_day=settings.SEND_LIMIT_USER_PER_DAY,
                    global_per_day=settings.SEND_LIMIT_GLOBAL_PER_DAY,
                ),
            )
        except SQLAlchemyError:
            logger.exception(
                "The sends could not be counted; not sending.",
                extra={"approval_id": approval_id, "agent_action_id": agent_action_id},
            )
            held_back = LimitReached(reason=NotSentReasonEnum.SEND_COUNT_UNAVAILABLE, retry_at=None)

        if held_back is None:
            return None

        logger.warning(
            "An approved message was held back.",
            extra={
                "operation": "send_limits",
                "approval_id": approval_id,
                "agent_action_id": agent_action_id,
                "user_id": user_id,
                "reason": held_back.reason.value,
            },
        )
        await self._agent_action_repository.set_not_sent(
            agent_action_id,
            approval_id=approval_id,
            reason=held_back.reason,
            retry_at=held_back.retry_at,
        )
        return held_back

    async def _approved_tool_result(
        self,
        *,
        agent_action: AgentAction,
        approval_id: str,
        edited_payload: dict[str, Any] | None,
    ) -> ToolResult:
        """
        The result of the approved gated call: the stored one when an
        earlier attempt already ran it, otherwise run it now and commit
        the result before anything else can fail. Raises
        _ApprovedCallNotSentError, storing nothing, when it wasn't sent, and
        _ApprovedCallNotRecordedError when storing the result failed.
        """

        stored = (agent_action.result or {}).get(TOOL_RESULT_KEY)

        if stored is not None:
            logger.info(
                "Reusing the stored result of an approved call; not running it again.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action.id,
                },
            )
            return ToolResult.from_dict(stored)

        # Re-check the user's CURRENT permission before a fresh call: the
        # action was authorized when it was prepared, but the user's role
        # may have changed since (roles are data). A stored result above
        # is not re-checked -- it is the output of a call that already ran.
        authorization = await self._authorization_service.authorize_action(
            user_id=agent_action.user_id,
            action=agent_action.to_dto(),
        )

        if authorization.is_allowed:
            tool_result = await self._call_once(
                agent_action=agent_action,
                approval_id=approval_id,
                edited_payload=edited_payload,
            )
        else:
            logger.warning(
                "Approved action no longer authorized for the user; not running it.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action.id,
                    "reason": authorization.reason,
                },
            )
            tool_result = ToolResult(
                tool_name=agent_action.tool_name or "",
                success=False,
                content="",
                evidence=(),
                execution_metadata={"error_type": "PermissionDenied", REFUSED_KEY: True},
                error="You are no longer permitted to perform this action, so it was not carried out.",
            )

        outcome = _outcome_of(tool_result)

        if outcome is SendOutcomeEnum.NOT_SENT:
            raise _ApprovedCallNotSentError(
                tool_result.execution_metadata.get(NOT_SENT_REASON_KEY),
                tool_result.execution_metadata.get(RETRY_AT_KEY),
            )

        if outcome is SendOutcomeEnum.NEEDS_CONFIRMATION:
            raise _ApprovedCallNeedsConfirmationError

        if outcome is SendOutcomeEnum.UNKNOWN:
            # Marked for the runtime too: the agent stops instead of trying
            # something else.
            tool_result = replace(
                tool_result,
                execution_metadata={**tool_result.execution_metadata, OUTCOME_UNKNOWN_KEY: True},
            )

        # Committed now, in its own transaction: from here on the call
        # has happened (or was refused), whatever fails next, so it is never
        # made again.
        await self._store_result(
            agent_action,
            {
                TOOL_RESULT_KEY: tool_result.to_dict(),
                SEND_OUTCOME_KEY: outcome.value,
                "approval_id": approval_id,
            },
        )

        return tool_result

    async def _call_once(
        self,
        *,
        agent_action: AgentAction,
        approval_id: str,
        edited_payload: dict[str, Any] | None,
    ) -> ToolResult:
        """
        Make the approved call within its time limit. An error out of it that
        says nothing about the send is a result with an unknown outcome.
        """

        tool_name = agent_action.tool_name or ""
        try:
            async with asyncio.timeout(get_settings().mcp_gateway.approved_send_limit_s):
                return await self._orchestrator.run_approved_tool(
                    agent_id=agent_action.agent_id,
                    tool_name=tool_name,
                    parameters=approved_parameters(
                        proposed=agent_action.parameters,
                        edited_payload=edited_payload,
                    ),
                    approval_token=approval_id,
                )
        except ToolNotFoundError as exc:
            # Switched off since the message was approved.
            raise _ApprovedCallNotSentError from exc
        except Exception as exc:
            logger.exception(
                "An approved call ended without a result.",
                extra={"approval_id": approval_id, "agent_action_id": agent_action.id},
            )
            return ToolResult(
                tool_name=tool_name,
                success=False,
                content="",
                execution_metadata={"error_type": type(exc).__name__},
                error=f"The outcome of tool '{tool_name}' is unknown.",
            )

    async def _store_result(self, agent_action: AgentAction, result: dict[str, Any]) -> None:
        """
        Commit the call's result, with a second try on a new connection: this
        is the only record that the message was sent.
        """

        # Read before a rollback expires them.
        action_id, message_id = agent_action.id, agent_action.message_id

        async def store(action: AgentAction) -> None:
            action.status = AgentActionStatusEnum.EXECUTING
            action.result = result
            action.executed_at = datetime.now(UTC)
            if result[SEND_OUTCOME_KEY] == SendOutcomeEnum.REFUSED.value:
                await self._send_slots.give_back(action_id)
            await self.commit()

        try:
            await store(agent_action)
        except Exception:
            await self.rollback()
            logger.warning(
                "Storing an approved call's result failed; trying once more.",
                extra={"agent_action_id": action_id},
                exc_info=True,
            )
            try:
                reloaded = await self._agent_action_repository.get(action_id, fresh=True)
                if reloaded is None:
                    raise AgentActionError("The approval's action was not found.")
                await store(reloaded)
                # Also expired by the rollback, and used by the caller.
                await self._message_service.get_by_id(message_id=message_id)
            except Exception as exc:
                raise _ApprovedCallNotRecordedError from exc

    async def _send_sentence(
        self,
        agent_action: AgentAction,
        send_outcome: SendOutcomeEnum,
        edited_payload: Mapping[str, Any] | None,
    ) -> str | None:
        """
        What to tell the user about the approved message, from its stored
        outcome. None when it didn't go out, and when an earlier try said it.
        """

        text = {
            SendOutcomeEnum.SENT: SENT_SENTENCE,
            SendOutcomeEnum.UNKNOWN: MAY_BE_SENT_SENTENCE,
        }.get(send_outcome)
        if text is None or (agent_action.result or {}).get(SEND_REPORTED_KEY):
            return None

        message = await self._orchestrator.describe_message(
            agent_action.tool_name or "",
            approved_parameters(proposed=agent_action.parameters, edited_payload=edited_payload),
        )
        return text.format(message=message)

    async def _report_without_answer(
        self,
        agent_action_id: str,
        send_outcome: SendOutcomeEnum,
        edited_payload: Mapping[str, Any] | None,
    ) -> None:
        """
        A failed resume leaves no answer to say that the message went out, so
        it gets a message of its own. In its own transaction, after the failure
        is recorded; if it can't be written, the next turn's history still has
        the outcome (SendNotes), and the card shows it.
        """

        try:
            agent_action = await self._agent_action_repository.get(agent_action_id, fresh=True)
            sentence = (
                await self._send_sentence(agent_action, send_outcome, edited_payload)
                if agent_action is not None
                else None
            )
            if agent_action is None or sentence is None:
                return
            originating = await self._message_service.get_by_id(message_id=agent_action.message_id)
            if originating is None or not (
                await self._agent_action_repository.lock_active_conversation(agent_action_id)
            ):
                await self.rollback()
                return

            await self._message_service.create(
                conversation_id=originating.conversation_id,
                request_id=uuid4(),
                parent_message_id=originating.id,
                role=MessageRoleEnum.ASSISTANT,
                content=sentence,
                metadata={RESUMED_ACTION_KEY: agent_action.id, SEND_REPORTED_KEY: True},
            )
            if TOOL_RESULT_KEY in (agent_action.result or {}):
                # Without a stored result there is no retry that could repeat it.
                agent_action.result = {**(agent_action.result or {}), SEND_REPORTED_KEY: True}
            await self.commit()
        except Exception:
            await self.rollback()
            logger.exception(
                "Could not tell the user about a send whose resume failed.",
                extra={"agent_action_id": agent_action_id},
            )

    async def _record_conversation_deleted(
        self,
        *,
        agent_action_id: str,
        approved: bool,
        shown: Callable[[AgentAction], ApprovalStateDTO],
    ) -> HitlResumeResult | None:
        """
        Finish the action of a deleted conversation: its result and outcome stay
        as stored, and there is no answer. Left as it is when that can't be
        written: nothing claims it any more.
        """

        try:
            agent_action = await self._agent_action_repository.get(agent_action_id, fresh=True)
            if agent_action is None:
                return None
            agent_action.status = (
                AgentActionStatusEnum.COMPLETED if approved else AgentActionStatusEnum.REJECTED
            )
            await self.commit()
            return result_of(shown(agent_action))
        except Exception:
            await self.rollback()
            logger.exception(
                "Could not finish the action of a deleted conversation.",
                extra={"agent_action_id": agent_action_id},
            )
            return None

    async def _record_failure(
        self,
        *,
        approval_id: str,
        agent_action_id: str,
        approved: bool,
        error: str,
        not_sent_reason: str | None = None,
        retry_at: str | None = None,
        shown: Callable[[AgentAction], ApprovalStateDTO],
    ) -> HitlResumeResult | None:
        """
        Mark the AgentAction FAILED in its own transaction, so a failed
        resume is visible in the database and not only in the logs. Returns
        the resulting state, or None when this write failed too (logged and
        dropped; the decision itself is unaffected either way).
        """

        try:
            agent_action = await self._agent_action_repository.get(
                agent_action_id,
                fresh=True,
            )

            if agent_action is None:
                return None

            agent_action.status = AgentActionStatusEnum.FAILED
            # Keep a stored tool result: it records that the approved
            # call already ran, which is what makes retry() safe.
            result = {
                **{
                    key: value
                    for key, value in (agent_action.result or {}).items()
                    # Of an earlier try.
                    if key not in (NOT_SENT_REASON_KEY, RETRY_AT_KEY)
                },
                "error": error,
                "approval_id": approval_id,
            }
            if approved and TOOL_RESULT_KEY not in result:
                # Proof for claim_resume(): once a call is made, this method
                # is only reached with its result stored.
                result[SEND_OUTCOME_KEY] = SendOutcomeEnum.NOT_SENT.value
                if not_sent_reason is not None:
                    result[NOT_SENT_REASON_KEY] = not_sent_reason
                    result[RETRY_AT_KEY] = retry_at
                await self._send_slots.give_back(agent_action_id)
            agent_action.result = result

            await self.commit()

            return result_of(shown(agent_action))

        except Exception:
            await self.rollback()

            logger.exception(
                "Failed to record resume failure on the AgentAction.",
                extra={
                    "operation": "resume_after_decision",
                    "approval_id": approval_id,
                    "agent_action_id": agent_action_id,
                },
            )
            return None
