"""
What deleting a conversation does to its approvals, and how the rest of the
system hears about it.

Lock order, everywhere: conversation, agent actions, approvals, agent runs. The
conversation's lock is never held during a send or an LLM call.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from application.services.agent_runs import AgentRunTracker
from application.services.approval_state import ApprovalTimeLimits, approval_state
from core.enums import AgentActionStatusEnum, ApprovalStatusEnum, SendOutcomeEnum

logger = get_logger(__name__)

CONVERSATION_DELETED_CHANNEL = "conversation_deleted"

_NOTIFY_TIMEOUT_S = 5.0


@dataclass(frozen=True, slots=True)
class UnconfirmedSend:
    """An approved message that may have gone out, or still may."""

    approval_id: str
    tool_name: str | None
    send_outcome: SendOutcomeEnum


async def cancel_unsent(*, session: AsyncSession, conversation_id: str) -> list[UnconfirmedSend]:
    """
    Cancel the approvals of a deleted conversation that sent nothing: the
    waiting ones, and the approved ones whose send never started. For good, also
    if the conversation is restored: the action becomes EXPIRED, which nothing
    claims. The caller holds the conversation's lock and commits.

    Returns the sends whose outcome isn't known. Those stay as they are.
    """

    limits = ApprovalTimeLimits.at(datetime.now(UTC))
    unconfirmed = []

    rows = await ApprovalRepository(session=session).list_for_conversation(conversation_id)
    for approval, action in rows:
        if approval.status is ApprovalStatusEnum.CANCELLED:
            continue
        outcome = approval_state(
            status=approval.status,
            decision_type=approval.decision_type,
            decided_at=approval.decided_at,
            action=action,
            limits=limits,
        ).send_outcome

        if outcome in (SendOutcomeEnum.SENDING, SendOutcomeEnum.UNKNOWN):
            unconfirmed.append(UnconfirmedSend(approval.id, action.tool_name, outcome))
        elif approval.status is ApprovalStatusEnum.WAITING or outcome in (
            SendOutcomeEnum.NOT_SENT,
            # Nobody can answer Google's question any more.
            SendOutcomeEnum.NEEDS_CONFIRMATION,
        ):
            approval.status = ApprovalStatusEnum.CANCELLED
            action.status = AgentActionStatusEnum.EXPIRED

    await session.flush()
    return unconfirmed


class ConversationDeletions:
    """
    Tells every API process to stop a deleted conversation's runs, once the
    delete is committed. Best effort: a run whose process doesn't hear it can't
    save anything, and cleanup waits for its time limit.
    """

    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        runs: AgentRunTracker,
        wake_cleanup: Callable[[], None],
    ) -> None:
        self._session_factory = session_factory
        self._runs = runs
        self._wake_cleanup = wake_cleanup

    def on_notify(self, conversation_id: str | None) -> None:
        if conversation_id is not None:
            self._runs.cancel(conversation_id)

    async def announce(self, conversation_id: str) -> None:
        """Never raises: the conversation is already deleted."""

        self._runs.cancel(conversation_id)
        self._wake_cleanup()
        try:
            async with asyncio.timeout(_NOTIFY_TIMEOUT_S), self._session_factory() as session:
                await session.execute(
                    text("select pg_notify(:channel, :id)"),
                    {"channel": CONVERSATION_DELETED_CHANNEL, "id": conversation_id},
                )
                await session.commit()
        except Exception:
            logger.warning(
                "Could not tell the other API processes about a deleted conversation.",
                extra={"operation": "announce_deletion", "conversation_id": conversation_id},
                exc_info=True,
            )
