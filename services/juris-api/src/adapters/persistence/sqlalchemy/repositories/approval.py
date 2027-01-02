"""
Approval persistence repository.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, load_only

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
    ApprovalStatusEnum,
    SendOutcomeEnum,
)


class ApprovalRepository(
    BaseRepository[Approval],
):
    """
    SQLAlchemy persistence implementation for approvals.

    Responsibilities:
    - persist approval entities,
    - retrieve approval entities,
    - save changes to approval entities.

    It does not:
    - implement approval lifecycle rules,
    - validate approval state,
    - decide approval/rejection,
    - handle expiry,
    - convert entities to DTOs.
    """

    _model = Approval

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
        entity: Approval,
    ) -> Approval:
        """
        Persist and return a new approval entity.
        """

        await self.persist(
            entity,
        )

        return entity

    async def get(
        self,
        approval_id: str,
    ) -> Approval | None:
        """
        Retrieve an approval by ID.
        """

        statement = select(self._model).where(
            self._model.id == approval_id,
        )

        result = await self._session.execute(
            statement,
        )

        return result.scalar_one_or_none()

    async def get_with_action(self, approval_id: str) -> tuple[Approval, AgentAction] | None:
        """An approval and the action it covers, as they are now."""

        rows = await self._session.execute(
            select(self._model, AgentAction)
            .join(AgentAction, AgentAction.id == self._model.agent_action_id)
            .where(self._model.id == approval_id)
            .options(defer(AgentAction.plan_snapshot)),
            execution_options={"populate_existing": True},
        )
        row = rows.one_or_none()
        return tuple(row) if row is not None else None

    async def lock_with_action(self, approval_id: str) -> tuple[Approval, AgentAction] | None:
        """As they are now, and nobody else changes them until this transaction ends."""

        rows = await self._session.execute(
            select(self._model, AgentAction)
            .join(AgentAction, AgentAction.id == self._model.agent_action_id)
            .where(self._model.id == approval_id)
            .options(defer(AgentAction.plan_snapshot))
            .with_for_update(of=(AgentAction, self._model)),
            execution_options={"populate_existing": True},
        )
        row = rows.one_or_none()
        return tuple(row) if row is not None else None

    async def lock_active_conversation(self, approval_id: str) -> bool:
        """
        Whether the approval's conversation isn't deleted, and keep it that way
        until this transaction ends (ConversationRepository.lock_active()).
        """

        statement = (
            select(Conversation.id)
            .join(Message, Message.conversation_id == Conversation.id)
            .join(AgentAction, AgentAction.message_id == Message.id)
            .join(self._model, self._model.agent_action_id == AgentAction.id)
            .where(self._model.id == approval_id, Conversation.deleted_at.is_(None))
            .with_for_update(read=True, of=Conversation)
        )

        return (await self._session.execute(statement)).scalar_one_or_none() is not None

    async def list_with_actions(
        self,
        *,
        approval_ids: Collection[str],
        requested_by: str,
    ) -> list[tuple[Approval, AgentAction]]:
        """One user's approvals among these ids, each with its action, in one query."""

        statement = (
            select(self._model, AgentAction)
            .join(AgentAction, AgentAction.id == self._model.agent_action_id)
            .where(
                self._model.id.in_(approval_ids),
                self._model.requested_by == requested_by,
            )
            # Only what their state is made of; a plan snapshot is large.
            .options(
                load_only(
                    self._model.status,
                    self._model.decision_type,
                    self._model.decided_at,
                    self._model.connection_id,
                ),
                load_only(AgentAction.status, AgentAction.result, AgentAction.updated_at),
            )
        )

        rows = await self._session.execute(statement)

        return [tuple(row) for row in rows]

    async def replace_in_message(
        self, *, conversation_id: str, old_id: str, shown: Mapping[str, Any]
    ) -> bool:
        """
        Put ``shown`` in place of an approval's id and times in the message
        that carries its card. False when no message does.
        """

        approval = Message.message_metadata["approval"]
        message = (
            await self._session.execute(
                select(Message)
                .where(
                    Message.conversation_id == conversation_id,
                    approval["approval_id"].as_string() == old_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if message is None:
            return False
        metadata = dict(message.message_metadata or {})
        message.message_metadata = {**metadata, "approval": {**metadata["approval"], **shown}}
        await self.flush()
        return True

    async def conversation_of(self, approval_id: str) -> str | None:
        return (
            await self._session.execute(
                select(Message.conversation_id)
                .join(AgentAction, AgentAction.message_id == Message.id)
                .join(self._model, self._model.agent_action_id == AgentAction.id)
                .where(self._model.id == approval_id)
            )
        ).scalar_one_or_none()

    async def list_for_conversation(
        self, conversation_id: str
    ) -> list[tuple[Approval, AgentAction]]:
        """Every approval of a conversation with its action, as they are now."""

        rows = await self._session.execute(
            select(self._model, AgentAction)
            .join(AgentAction, AgentAction.id == self._model.agent_action_id)
            .join(Message, Message.id == AgentAction.message_id)
            .where(Message.conversation_id == conversation_id)
            .order_by(self._model.created_at)
            .options(defer(AgentAction.plan_snapshot)),
            execution_options={"populate_existing": True},
        )

        return [tuple(row) for row in rows]

    async def list_unsent(
        self, *, conversation_ids: Collection[str] | None = None, lock: bool = False
    ) -> list[tuple[Approval, AgentAction]]:
        """
        Every send that is approved and, by its row, not made (the states in
        which AgentActionRepository.claim_resume() would send it, however old),
        every one that waits for a decision, and every one from a user's own
        account whose end the MCP gateway could still tell. Oldest first.
        """

        result = AgentAction.result
        never_sent = or_(
            AgentAction.status == AgentActionStatusEnum.PENDING_APPROVAL,
            and_(
                AgentAction.status == AgentActionStatusEnum.FAILED,
                result[SEND_OUTCOME_KEY].as_string() == SendOutcomeEnum.NOT_SENT.value,
            ),
            and_(
                AgentAction.status == AgentActionStatusEnum.EXECUTING,
                self._model.connection_id.is_not(None),
            ),
        )
        statement = (
            select(self._model, AgentAction)
            .join(AgentAction, AgentAction.id == self._model.agent_action_id)
            .where(
                AgentAction.action_type == ActionTypeEnum.SEND,
                result[TOOL_RESULT_KEY].as_string().is_(None),
                never_sent,
                or_(
                    and_(
                        self._model.decision_type.in_(
                            (ApprovalDecisionEnum.APPROVE, ApprovalDecisionEnum.EDIT)
                        ),
                        # Replaced by a newer approval of the same message.
                        self._model.status != ApprovalStatusEnum.CANCELLED,
                    ),
                    and_(
                        self._model.decision_type.is_(None),
                        self._model.status == ApprovalStatusEnum.WAITING,
                    ),
                ),
            )
            .order_by(self._model.created_at)
            .options(defer(AgentAction.plan_snapshot))
        )
        if conversation_ids is not None:
            statement = statement.join(Message, Message.id == AgentAction.message_id).where(
                Message.conversation_id.in_(conversation_ids)
            )
        if lock:
            statement = statement.with_for_update(of=(AgentAction, self._model))

        rows = await self._session.execute(statement, execution_options={"populate_existing": True})
        return [tuple(row) for row in rows]

    async def save(
        self,
        *,
        entity: Approval,
    ) -> Approval:
        """
        Persist changes to an existing approval entity.

        Lifecycle/state validation remains in
        ApprovalLifecycleService.
        """

        await self.flush()

        return entity

    async def save_decision(
        self,
        *,
        entity: Approval,
    ) -> bool:
        """
        Write the decision set on entity, only if the approval is still
        WAITING in the database. True when this call recorded it.

        One conditional UPDATE, so of two concurrent decisions (approve
        and reject, in any workers) only one is recorded: Postgres
        re-checks the WHERE clause against the row a concurrent winner
        committed. Either way entity is reloaded from the row afterwards:
        the recorded decision, or on False the decision that won (its
        own unwritten changes are discarded). The caller commits.

        Never recorded when the conversation is deleted. The caller locks it
        first (lock_active_conversation()).
        """

        statement = (
            update(self._model)
            .where(
                self._model.id == entity.id,
                self._model.status == ApprovalStatusEnum.WAITING,
                exists().where(
                    AgentAction.id == self._model.agent_action_id,
                    Message.id == AgentAction.message_id,
                    Conversation.id == Message.conversation_id,
                    Conversation.deleted_at.is_(None),
                ),
            )
            .values(
                status=entity.status,
                approved_by=entity.approved_by,
                decision_type=entity.decision_type,
                decision_reason=entity.decision_reason,
                edited_payload=entity.edited_payload,
                connection_id=entity.connection_id,
                account_hash=entity.account_hash,
                decided_at=entity.decided_at,
            )
            .returning(self._model.id)
        )

        result = await self._session.execute(
            statement,
        )
        recorded = result.scalar_one_or_none() is not None

        await self._session.refresh(entity)

        return recorded
