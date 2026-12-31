"""
After a database backup is restored: cancels what it still calls approved and
not sent.

The backup doesn't know what was sent after it was made, and neither do the
gateway's used approvals, which are in it too. So nobody can say whether these
messages went out. They get the outcome "unknown", which nothing sends again,
and the user is told to check.

A card that still waits for a decision has the same problem: its message may
have been approved and sent after the backup, and approving it now would send
it twice. Those can be closed too.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from core.constants import SEND_OUTCOME_KEY
from core.enums import AgentActionStatusEnum, ApprovalStatusEnum, SendOutcomeEnum
from core.utils.datetime import utcnow

logger = get_logger(__name__)


class SendsChangedError(Exception):
    """There is more to cancel than was shown; nothing was changed."""


@dataclass(frozen=True, slots=True)
class UnsentAction:
    approval_id: str
    tool_name: str | None
    decided_at: datetime | None


@dataclass(frozen=True, slots=True)
class CancelPlan:
    approved: tuple[UnsentAction, ...]
    # Not decided yet.
    waiting: tuple[UnsentAction, ...]


class SendsAfterRestore:
    """``conversation_ids`` limits it to those conversations, for tests."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        conversation_ids: Collection[str] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._conversation_ids = conversation_ids

    async def plan(self) -> CancelPlan:
        """Read only."""

        async with self._session_factory() as session:
            return _plan(await self._unsent(session))

    async def cancel(
        self, *, shown: CancelPlan, with_waiting: bool, by: str, reason: str
    ) -> CancelPlan:
        """
        All in one transaction. What it cancelled; SendsChangedError if that
        is more than ``shown``.
        """

        async with self._session_factory() as session, session.begin():
            rows = await self._unsent(session, lock=True)
            plan = _plan(rows)
            if not with_waiting:
                plan = CancelPlan(approved=plan.approved, waiting=())
            known = {item.approval_id for item in (*shown.approved, *shown.waiting)}
            chosen = {item.approval_id for item in (*plan.approved, *plan.waiting)}
            if not chosen <= known:
                raise SendsChangedError

            for approval, action in rows:
                if approval.id not in chosen:
                    continue
                if approval.decision_type is None:
                    approval.status = ApprovalStatusEnum.EXPIRED
                    action.status = AgentActionStatusEnum.EXPIRED
                    continue
                # claim_resume() never takes this state, and a stored approval
                # token is refused for it (verifier.py).
                action.status = AgentActionStatusEnum.FAILED
                action.result = {
                    "error": "cancelled_after_restore",
                    "approval_id": approval.id,
                    SEND_OUTCOME_KEY: SendOutcomeEnum.UNKNOWN.value,
                    "cancelled_by": by,
                    "cancelled_at": utcnow().isoformat(),
                    "reason": reason,
                }
        logger.warning(
            "Approved sends were cancelled after a restore.",
            extra={
                "operation": "sends_after_restore",
                "approved": len(plan.approved),
                "waiting": len(plan.waiting),
                "cancelled_by": by,
            },
        )
        return plan

    async def _unsent(
        self, session: AsyncSession, *, lock: bool = False
    ) -> list[tuple[Approval, AgentAction]]:
        return await ApprovalRepository(session=session).list_unsent(
            conversation_ids=self._conversation_ids, lock=lock
        )


def _plan(rows: list[tuple[Approval, AgentAction]]) -> CancelPlan:
    items = [
        (
            approval.decision_type is None,
            UnsentAction(approval.id, action.tool_name, approval.decided_at),
        )
        for approval, action in rows
    ]
    return CancelPlan(
        approved=tuple(item for waiting, item in items if not waiting),
        waiting=tuple(item for waiting, item in items if waiting),
    )
