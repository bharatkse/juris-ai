"""
Which gated calls (an email, a Slack post) a chat turn has already made, from
the stored actions. The agent runtime asks before it proposes another one
(AgentContinuationService._execute_gated_tool()).
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.agent_action import AgentActionRepository
from application.authorization.approval_lifecycle.verifier import approved_parameters
from application.services.approval_state import was_sent
from core.utils.canonical_json import canonical_json


class SentCallsReader:
    """
    Implements agentic.agents.runtime.continuation.SentCalls. Process-lifetime,
    so it takes a session factory and opens a session per call.
    """

    def __init__(self, *, session_factory: Callable[[], AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __call__(self, *, thread_id: str, user_id: str) -> list[list[str]]:
        """
        [tool name, canonical arguments] of each call the turn (one thread_id
        per user message) made successfully: as the agent proposed it and, if
        the user edited it, as it was sent.
        """

        async with self._session_factory() as session:
            rows = await AgentActionRepository(session=session).list_decided_sends(
                thread_id=thread_id, user_id=user_id
            )

        return [
            [tool_name, canonical_json(arguments)]
            for tool_name, proposed, edited_payload, result in rows
            if was_sent(result)
            for arguments in (
                proposed,
                approved_parameters(proposed=proposed, edited_payload=edited_payload),
            )
        ]
