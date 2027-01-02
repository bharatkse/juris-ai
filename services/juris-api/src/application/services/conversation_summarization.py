"""
Within-conversation history compression.

Scoped to a single conversation: the summary lives on that
Conversation row and is never read by any other conversation. It is
not cross-session memory; nothing here persists facts across
conversations.

Folds messages older than UNSUMMARIZED_MESSAGE_LIMIT into a
compact rolling summary (Conversation.rolling_summary) instead of
either replaying an ever-growing raw history or silently discarding
old context. See ChatService._build_chat_request for how the result
is used: the summary is prepended to history in place of the raw
messages it replaces, then everything still goes through the token
budget in agentic/agents/prompts/token_budget.py as the final,
model-real-context-window safety net.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm.attributes import set_committed_value

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.conversation import ConversationRepository
from agentic.agents.prompts.token_budget import count_tokens, estimate_tokens
from application.services.base import BaseService
from config.settings import get_settings
from core.deadline import remaining_seconds
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.dto.inference import InferencePolicy, LLMTask
from core.enums import MessageRoleEnum
from core.usage import usage_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from adapters.clients.llm.base import LLMClient
    from adapters.persistence.sqlalchemy.models.conversation import (
        Conversation,
    )
    from adapters.persistence.sqlalchemy.models.message import (
        Message,
    )
    from application.services.message import MessageService

logger = get_logger(__name__)

# Recent messages kept verbatim in every prompt; anything older than this
# many unsummarized messages gets folded into rolling_summary instead.
#
# This is the "20" that used to be chat.py's hardcoded fetch limit,
# repurposed as the summarization trigger boundary rather than the
# final truncation mechanism -- that job now belongs to the token
# budget in agentic/agents/prompts/token_budget.py, which applies
# regardless of how history got assembled. The two layer: this decides
# WHAT gets folded into prose vs kept verbatim; the token budget
# decides what fits the model actually serving the request.
UNSUMMARIZED_MESSAGE_LIMIT = 20

# Generous DB-fetch cap so a pathologically long, never-summarized
# conversation doesn't pull unbounded history into memory here. If a
# conversation exceeds this before ever being summarized (only
# possible if summarization has been failing), everything fetched is
# treated as unsummarized and folded in at once.
SUMMARIZATION_FETCH_LIMIT = 500

# Caps the summary's own length so it can only ever consume a bounded,
# known slice of the per-request history budget instead of growing
# unboundedly across a very long conversation and eating further into
# that budget each time it's regenerated.
SUMMARY_MAX_OUTPUT_TOKENS = 512

_SUMMARIZATION_SYSTEM_PROMPT = (
    "You compress conversation history for a legal assistant. Produce a "
    "compact, factual summary of the conversation so far, preserving "
    "concrete facts, decisions, and open questions the user raised. Do "
    "not add commentary, opinions, or information not present in the "
    "conversation. Write plain prose, not a transcript."
)


class ConversationSummarizationService(BaseService):
    """
    Ensures a conversation's unsummarized tail never grows unbounded.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        message_service: MessageService,
        llm_client: LLMClient,
        inference_policy: InferencePolicy | None = None,
        summary_session_factory: Callable[[], AsyncSession] | None = None,
    ) -> None:
        super().__init__(session)
        # Where the summary is written: a short transaction of its own, so
        # the conversation's row isn't locked for the rest of the turn, LLM
        # calls included (a delete would wait for all of it). None: the
        # request session (unit tests).
        self._summary_session_factory = summary_session_factory
        self._message_service = message_service
        self._llm_client = llm_client
        self._inference_policy = inference_policy or InferencePolicy()

    async def ensure_summarized(
        self,
        *,
        conversation: Conversation,
        turn_lifecycle: bool = False,
    ) -> Conversation:
        """
        Fold messages older than the most recent UNSUMMARIZED_MESSAGE_LIMIT
        into conversation.rolling_summary, if there's a large-enough
        unsummarized tail to justify it, and persist the result.

        Best-effort: a summarization failure is logged and swallowed --
        callers get a usable (unsummarized-for-now) conversation back
        rather than a broken request. That includes a call cut off by
        its time limit and one refused by the request's token quota
        (see _summarize()).

        ``turn_lifecycle`` (chat.turn_lifecycle, decided once per turn by
        ChatService): read only messages that belong in the LLM context
        (complete, no superseded HITL placeholder, no failed or cancelled
        turn), with the summary anchor applied in SQL.
        """

        if turn_lifecycle:
            unsummarized = await self._message_service.list_unsummarized(
                conversation_id=conversation.id,
                after=conversation.rolling_summary_through_created_at,
                limit=SUMMARIZATION_FETCH_LIMIT,
            )
        else:
            messages = await self._message_service.list(
                conversation_id=conversation.id,
                limit=SUMMARIZATION_FETCH_LIMIT,
            )

            unsummarized = self._unsummarized_tail(
                conversation=conversation,
                messages=messages,
            )

        if len(unsummarized) <= UNSUMMARIZED_MESSAGE_LIMIT:
            return conversation

        to_fold = unsummarized[:-UNSUMMARIZED_MESSAGE_LIMIT]
        kept_verbatim = unsummarized[-UNSUMMARIZED_MESSAGE_LIMIT:]

        try:
            summary = await self._summarize(
                previous_summary=conversation.rolling_summary,
                messages=to_fold,
            )
            await self._store(
                conversation=conversation,
                summary=summary,
                through=to_fold[-1].created_at,
            )

        except Exception:
            logger.exception(
                "Conversation summarization failed; continuing with the "
                "existing (unsummarized or stale) state.",
                extra={"conversation_id": str(conversation.id)},
            )
            return conversation

        logger.info(
            "Folded older message(s) into rolling_summary.",
            extra={
                "conversation_id": str(conversation.id),
                "folded_count": len(to_fold),
                "kept_verbatim_count": len(kept_verbatim),
            },
        )

        return conversation

    async def _store(self, *, conversation: Conversation, summary: str, through: datetime) -> None:
        """
        Committed at once: it covers earlier, committed messages, so it holds
        whether or not this turn succeeds.
        """

        if self._summary_session_factory is None:
            conversation.rolling_summary = summary
            conversation.rolling_summary_through_created_at = through
            await self.flush()
            await self.refresh(conversation)
            return

        async with self._summary_session_factory() as session:
            await ConversationRepository(session=session).store_summary(
                conversation_id=conversation.id,
                summary=summary,
                through=through,
            )
            await session.commit()

        # Not as changes: the request session must not write them again.
        set_committed_value(conversation, "rolling_summary", summary)
        set_committed_value(conversation, "rolling_summary_through_created_at", through)

    @staticmethod
    def _unsummarized_tail(
        *,
        conversation: Conversation,
        messages: list[Message],
    ) -> list[Message]:
        anchor = conversation.rolling_summary_through_created_at

        if anchor is None:
            return messages

        # Events fetched in chronological (ascending) order -- everything
        # at or before the boundary has already been folded in.
        return [message for message in messages if message.created_at > anchor]

    async def _summarize(
        self,
        *,
        previous_summary: str | None,
        messages: list[Message],
    ) -> str:
        transcript = "\n".join(f"{message.role.value}: {message.content}" for message in messages)

        user_content = (
            f"Previous summary:\n{previous_summary}\n\n" if previous_summary else ""
        ) + f"Conversation to fold in:\n{transcript}"

        # settings.llm.SUMMARIZATION_MODEL, not whatever default model the
        # client defaults to -- one config point, deliberately easy to
        # revert (see its docstring in config/llm.py: based on a single
        # spot-check, not a calibration).
        summarization_model = get_settings().llm.SUMMARIZATION_MODEL

        inference = self._inference_policy.resolve(
            LLMTask.SUMMARIZATION,
            model=summarization_model,
            max_output_tokens=SUMMARY_MAX_OUTPUT_TOKENS,
        )

        request = LLMRequestDTO(
            messages=(
                LLMMessageDTO(
                    role=MessageRoleEnum.SYSTEM,
                    content=_SUMMARIZATION_SYSTEM_PROMPT,
                ),
                LLMMessageDTO(
                    role=MessageRoleEnum.USER,
                    content=user_content,
                ),
            ),
            inference=inference,
        )

        # The call is part of the user's request (review G1): its tokens go
        # to the request's usage (a scope ChatService's tally collects) and
        # count toward the request's token quota, and it may take at most
        # SUMMARIZATION_TIMEOUT_S of what is left of the request's deadline.
        timeout = get_settings().llm.SUMMARIZATION_TIMEOUT_S
        remaining = remaining_seconds()

        if remaining is not None:
            timeout = min(timeout, remaining)

        if timeout <= 0:
            raise TimeoutError("No time left in the request to summarize the conversation.")

        with usage_scope(estimate_tokens=estimate_tokens):
            async with asyncio.timeout(timeout):
                response = await self._llm_client.generate(request=request)

        summary = response.content.strip()

        # Cheap, real signal for whenever a quality complaint surfaces
        # later -- there's no automated summarization-quality harness
        # today (unlike the answer-quality gate's calibration script),
        # so this is the only ongoing visibility into what model
        # produced a given summary and how long it came out.
        logger.info(
            "Conversation summarized.",
            extra={
                "operation": "summarize_conversation",
                "model": summarization_model,
                "summary_tokens": count_tokens(summary),
                "folded_message_count": len(messages),
            },
        )

        return summary
