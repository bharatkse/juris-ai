"""
Agent action persistence repository.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.constants import (
    NOT_SENT_REASON_KEY,
    RETRY_AT_KEY,
    SEND_OUTCOME_KEY,
    TOOL_RESULT_KEY,
)
from core.enums import (
    ActionTypeEnum,
    AgentActionStatusEnum,
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
    NotSentReasonEnum,
    SendOutcomeEnum,
)
from core.utils.datetime import utcnow


@dataclass(frozen=True, slots=True)
class ClaimedAction:
    user_id: str
    # Whether its call was made already; its stored result is then used again.
    has_result: bool


class AgentActionRepository(BaseRepository[AgentAction]):
    """
    SQLAlchemy persistence implementation for agent actions.

    The repository is responsible only for persistence and retrieval.

    It does not:
    - construct business entities,
    - calculate fingerprints,
    - authorize actions,
    - evaluate HITL policy,
    - create approvals,
    - execute actions,
    - convert entities to DTOs.
    """

    _model = AgentAction

    def __init__(
        self,
        *,
        session: AsyncSession,
    ) -> None:
        super().__init__(
            session=session,
        )

    async def create(
        self,
        *,
        entity: AgentAction,
    ) -> AgentAction:
        """
        Persist and return an agent action entity.
        """

        await self.persist(
            entity,
        )

        return entity

    async def get(
        self,
        action_id: str,
        *,
        fresh: bool = False,
    ) -> AgentAction | None:
        """
        Retrieve an agent action by ID.

        fresh: overwrite an instance this session already loaded with the
        row's current values, after another request may have changed it.
        """

        statement = select(self._model).where(
            self._model.id == action_id,
        )

        result = await self._session.execute(
            statement,
            execution_options={"populate_existing": fresh},
        )

        return result.scalar_one_or_none()

    async def lock_active_conversation(self, action_id: str) -> bool:
        """
        Whether the action's conversation isn't deleted, and keep it that way
        until this transaction ends (ConversationRepository.lock_active()).
        """

        statement = (
            select(Conversation.id)
            .join(Message, Message.conversation_id == Conversation.id)
            .join(self._model, self._model.message_id == Message.id)
            .where(self._model.id == action_id, Conversation.deleted_at.is_(None))
            .with_for_update(read=True, of=Conversation)
        )

        return (await self._session.execute(statement)).scalar_one_or_none() is not None

    async def claim_resume(
        self,
        action_id: str,
        *,
        approval_id: str,
        decided_after: datetime,
        stale_before: datetime | None,
    ) -> ClaimedAction | None:
        """
        Atomically move a decided approval's action to EXECUTING. Not None
        when this call made the change, which is what allows its caller to send.

        - Nothing left to send (a rejection, or a stored tool result): from
          PENDING_APPROVAL or FAILED, or, when stale_before is given, from
          an EXECUTING left without an update since then.
        - An approved call not made yet: only when the row proves that
          (PENDING_APPROVAL, or FAILED with send_outcome "not_sent"), and
          only for a decision made after decided_after.

        An EXECUTING call without a result is therefore never claimed: it
        may have been sent. One conditional UPDATE, so concurrent callers
        (in any worker) can't both win: Postgres re-checks the WHERE clause
        against the row a concurrent winner committed. The caller commits.

        Never when the conversation is deleted: the UPDATE checks it, and the
        conversation is locked first, so a delete under way is waited for and
        seen. The caller's commit releases the lock before anything is sent.
        """

        if not await self.lock_active_conversation(action_id):
            return None

        status = self._model.status
        result = self._model.result

        def decided(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
            return exists().where(
                Approval.id == approval_id,
                Approval.agent_action_id == self._model.id,
                # Cancelled: a newer approval of the same message counts.
                Approval.status != ApprovalStatusEnum.CANCELLED,
                *conditions,
            )

        in_active_conversation = exists().where(
            Message.id == self._model.message_id,
            Conversation.id == Message.conversation_id,
            Conversation.deleted_at.is_(None),
        )
        nothing_to_send = or_(
            result[TOOL_RESULT_KEY].as_string().is_not(None),
            decided(Approval.decision_type == ApprovalDecisionEnum.REJECT),
        )
        restartable: ColumnElement[bool] = status.in_(
            (AgentActionStatusEnum.PENDING_APPROVAL, AgentActionStatusEnum.FAILED)
        )
        if stale_before is not None:
            restartable = or_(
                restartable,
                and_(
                    status == AgentActionStatusEnum.EXECUTING,
                    self._model.updated_at < stale_before,
                ),
            )

        never_sent = and_(
            result[TOOL_RESULT_KEY].as_string().is_(None),
            or_(
                status == AgentActionStatusEnum.PENDING_APPROVAL,
                and_(
                    status == AgentActionStatusEnum.FAILED,
                    result[SEND_OUTCOME_KEY].as_string() == SendOutcomeEnum.NOT_SENT.value,
                ),
            ),
            decided(
                Approval.decision_type.in_(
                    (ApprovalDecisionEnum.APPROVE, ApprovalDecisionEnum.EDIT)
                ),
                Approval.decided_at > decided_after,
            ),
        )

        statement = (
            update(self._model)
            .where(
                self._model.id == action_id,
                in_active_conversation,
                or_(and_(nothing_to_send, restartable), never_sent),
            )
            .values(
                status=AgentActionStatusEnum.EXECUTING,
                updated_at=utcnow(),
            )
            .returning(self._model.user_id, result[TOOL_RESULT_KEY].as_string().is_not(None))
            # The caller reads the row again (get(fresh=True)).
            .execution_options(synchronize_session=False)
        )

        row = (await self._session.execute(statement)).one_or_none()
        return None if row is None else ClaimedAction(user_id=row[0], has_result=row[1])

    async def claim_confirmation(
        self, action_id: str, *, approval_id: str, decided_after: datetime
    ) -> bool:
        """
        Take the one answer to Google's question: from "needs_confirmation" to an
        EXECUTING without a result, which nothing claims and which reads as
        sending, then unknown. One conditional UPDATE, so of two answers one
        wins. Never when the conversation is deleted. The caller commits before
        it passes the answer on.
        """

        if not await self.lock_active_conversation(action_id):
            return False
        claimed = await self._session.execute(
            update(self._model)
            .where(
                self._model.id == action_id,
                self._model.status == AgentActionStatusEnum.EXECUTING,
                self._model.result[TOOL_RESULT_KEY].as_string().is_(None),
                self._model.result[SEND_OUTCOME_KEY].as_string()
                == SendOutcomeEnum.NEEDS_CONFIRMATION.value,
                exists().where(
                    Approval.id == approval_id,
                    Approval.agent_action_id == self._model.id,
                    Approval.status != ApprovalStatusEnum.CANCELLED,
                    Approval.decided_at > decided_after,
                ),
            )
            .values(updated_at=utcnow(), result={"approval_id": approval_id})
            .returning(self._model.id)
            .execution_options(synchronize_session=False)
        )
        return claimed.scalar_one_or_none() is not None

    async def set_confirmed(
        self, action_id: str, *, approval_id: str, result: Mapping[str, Any]
    ) -> bool:
        """
        Store how a send from the user's own account ended, as the MCP gateway
        says: only while the row doesn't say it itself. FAILED, which
        claim_resume() takes to go on with the conversation, or to send a
        message that is proven unsent.
        """

        stored = await self._session.execute(
            update(self._model)
            .where(
                self._model.id == action_id,
                self._model.status == AgentActionStatusEnum.EXECUTING,
                self._model.result[TOOL_RESULT_KEY].as_string().is_(None),
            )
            .values(
                status=AgentActionStatusEnum.FAILED,
                updated_at=utcnow(),
                result={**result, "approval_id": approval_id},
            )
            .returning(self._model.id)
            .execution_options(synchronize_session=False)
        )
        return stored.scalar_one_or_none() is not None

    async def set_needs_confirmation(
        self,
        action_id: str,
        *,
        approval_id: str,
        reason: NotSentReasonEnum | None = None,
        retry_at: datetime | None = None,
    ) -> bool:
        """
        Google waits for the user's answer and nothing was sent. ``reason``: why
        their last answer could not be passed on.
        """

        result: dict[str, Any] = {
            SEND_OUTCOME_KEY: SendOutcomeEnum.NEEDS_CONFIRMATION.value,
            "approval_id": approval_id,
        }
        if reason is not None:
            result[NOT_SENT_REASON_KEY] = reason.value
            result[RETRY_AT_KEY] = retry_at.isoformat() if retry_at is not None else None
        stored = await self._session.execute(
            update(self._model)
            .where(
                self._model.id == action_id,
                self._model.status == AgentActionStatusEnum.EXECUTING,
                self._model.result[TOOL_RESULT_KEY].as_string().is_(None),
            )
            .values(updated_at=utcnow(), result=result)
            .returning(self._model.id)
            .execution_options(synchronize_session=False)
        )
        return stored.scalar_one_or_none() is not None

    async def set_not_sent(
        self,
        action_id: str,
        *,
        approval_id: str,
        reason: NotSentReasonEnum,
        retry_at: datetime | None,
    ) -> None:
        """
        Undo claim_resume() in its own transaction, saying why nothing was sent.
        A retry may claim the action again.
        """

        await self._session.execute(
            update(self._model)
            .where(self._model.id == action_id)
            .values(
                status=AgentActionStatusEnum.FAILED,
                updated_at=utcnow(),
                result={
                    "error": "not_sent",
                    "approval_id": approval_id,
                    SEND_OUTCOME_KEY: SendOutcomeEnum.NOT_SENT.value,
                    NOT_SENT_REASON_KEY: reason.value,
                    RETRY_AT_KEY: retry_at.isoformat() if retry_at is not None else None,
                },
            )
            .execution_options(synchronize_session=False)
        )

    async def list_decided_sends(
        self,
        *,
        thread_id: str,
        user_id: str,
    ) -> list[tuple[AgentAction, Approval]]:
        """The approved or edited sends of one turn, oldest first."""

        return await self._list_decided_sends(self._model.thread_id == thread_id, user_id=user_id)

    async def list_decided_sends_of_messages(
        self,
        *,
        conversation_id: str,
        message_ids: Collection[str],
        user_id: str,
    ) -> list[tuple[AgentAction, Approval]]:
        """
        The approved or edited sends of the turns these user messages started,
        in this conversation only, oldest first.
        """

        return await self._list_decided_sends(
            self._model.message_id.in_(message_ids),
            exists().where(
                Message.id == self._model.message_id,
                Message.conversation_id == conversation_id,
            ),
            user_id=user_id,
        )

    async def _list_decided_sends(
        self, *conditions: ColumnElement[bool], user_id: str
    ) -> list[tuple[AgentAction, Approval]]:
        rows = await self._session.execute(
            select(self._model, Approval)
            .join(Approval, Approval.agent_action_id == self._model.id)
            .where(
                *conditions,
                self._model.user_id == user_id,
                self._model.action_type == ActionTypeEnum.SEND,
                self._model.tool_name.is_not(None),
                Approval.decision_type.in_(
                    (ApprovalDecisionEnum.APPROVE, ApprovalDecisionEnum.EDIT)
                ),
                Approval.status != ApprovalStatusEnum.CANCELLED,
            )
            .order_by(self._model.created_at.asc())
        )

        return list(rows.tuples())

    async def get_by_execution(
        self,
        execution_id: str,
    ) -> list[AgentAction]:
        """
        Retrieve agent actions belonging to an execution.

        Results are ordered by creation time.
        """

        statement = (
            select(self._model)
            .where(
                self._model.execution_id == execution_id,
            )
            .order_by(
                self._model.created_at.asc(),
            )
        )

        result = await self._session.execute(
            statement,
        )

        return list(
            result.scalars().all(),
        )
