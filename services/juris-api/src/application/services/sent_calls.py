"""
Which gated calls (an email, a Slack post) a chat turn has already made, from
the stored actions. The agent runtime asks before it proposes another one
(AgentContinuationService._execute_gated_tool()).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.agent_action import AgentActionRepository
from application.authorization.approval_lifecycle.verifier import approved_parameters
from application.services.approval_state import ApprovalTimeLimits, send_outcome_of
from core.dto.agent_action import SentCallDTO
from core.enums import SendOutcomeEnum


class SentCallsReader:
    """
    Implements agentic.agents.runtime.continuation.SentCalls. Process-lifetime,
    so it takes a session factory and opens a session per call.
    """

    def __init__(self, *, session_factory: Callable[[], AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __call__(self, *, thread_id: str, user_id: str) -> list[SentCallDTO]:
        """
        Each call the turn (one thread_id per user message) made, or may have
        made. One that is proven not sent, or was refused, is left out.
        """

        async with self._session_factory() as session:
            rows = await AgentActionRepository(session=session).list_decided_sends(
                thread_id=thread_id, user_id=user_id
            )

        limits = ApprovalTimeLimits.at(datetime.now(UTC))
        calls = []
        for action, approval in rows:
            outcome = send_outcome_of(action=action, decided_at=approval.decided_at, limits=limits)
            if outcome in (SendOutcomeEnum.NOT_SENT, SendOutcomeEnum.REFUSED):
                continue
            calls.append(
                SentCallDTO(
                    tool_name=action.tool_name or "",
                    proposed=dict(action.parameters),
                    sent=approved_parameters(
                        proposed=action.parameters, edited_payload=approval.edited_payload
                    ),
                    confirmed=outcome is SendOutcomeEnum.SENT,
                )
            )
        return calls
