"""
Agent action persistence repository.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.constants import SEND_OUTCOME_KEY, TOOL_RESULT_KEY
from core.enums import (
    ActionTypeEnum,
    AgentActionStatusEnum,
    ApprovalDecisionEnum,
    SendOutcomeEnum,
)
from core.utils.datetime import utcnow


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
    ) -> bool:
        """
        Atomically move a decided approval's action to EXECUTING. True when
        this call made the change, which is what allows its caller to send.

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
            return False

        status = self._model.status
        result = self._model.result

        def decided(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
            return exists().where(
                Approval.id == approval_id,
                Approval.agent_action_id == self._model.id,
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
            .returning(self._model.id)
            # The caller reads the row again (get(fresh=True)).
            .execution_options(synchronize_session=False)
        )

        return (await self._session.execute(statement)).scalar_one_or_none() is not None

    async def list_decided_sends(
        self,
        *,
        thread_id: str,
        user_id: str,
    ) -> list[tuple[str, Mapping[str, Any], Mapping[str, Any] | None, Mapping[str, Any] | None]]:
        """
        The approved or edited sends of one turn, oldest first: tool name,
        proposed parameters, the user's edits, and the stored result.
        """

        rows = await self._session.execute(
            select(
                self._model.tool_name,
                self._model.parameters,
                Approval.edited_payload,
                self._model.result,
            )
            .join(Approval, Approval.agent_action_id == self._model.id)
            .where(
                self._model.thread_id == thread_id,
                self._model.user_id == user_id,
                self._model.action_type == ActionTypeEnum.SEND,
                self._model.tool_name.is_not(None),
                Approval.decision_type.in_(
                    (ApprovalDecisionEnum.APPROVE, ApprovalDecisionEnum.EDIT)
                ),
            )
            .order_by(self._model.created_at.asc())
        )

        return [
            (tool_name or "", parameters, edited_payload, result)
            for tool_name, parameters, edited_payload, result in rows
        ]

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
