"""
Chat service.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import aclosing
from typing import TYPE_CHECKING, Any
from uuid import UUID

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from agentic.orchestration.schemas.request import OrchestratorRequest
from agentic.orchestration.schemas.response import Citation, OrchestratorResponse, Source
from application.services.base import BaseService
from application.services.conversation_summarization import (
    UNSUMMARIZED_MESSAGE_LIMIT,
)
from application.services.internal_dto.chat import ChatResultDTO
from application.services.internal_dto.stream import ChatStreamChunkDTO
from application.services.message import answer_status, citations_payload
from application.services.send_notes import SendNotes
from core.constants import ERROR_CLIENT_DISCONNECTED, ERROR_INTERNAL_SERVER_ERROR
from core.enums import MessageRoleEnum, MessageStatusEnum
from core.exceptions.base import AppError
from core.exceptions.httpx import ConversationDeletedError
from core.exceptions.input_screening import InputRejectedError
from core.exceptions.rate_limit import RequestTokenQuotaExceededError
from core.models.conversation import ConversationMessageSchema
from core.quota import QuotaStatus, QuotaWindowStatus
from core.request_context import current_request_context
from core.runtime_config import current_runtime_config
from core.types import ConversationId, MessageId, UserId
from core.usage import request_token_quota, usage_scope, usage_tally
from core.utils.prompt_safety import render_reference_block

if TYPE_CHECKING:
    from adapters.persistence.sqlalchemy.models.conversation import (
        Conversation as ConversationModel,
    )
    from adapters.persistence.sqlalchemy.models.message import (
        Message,
    )
    from agentic.orchestration.orchestrator import AIOrchestrator
    from application.services.action_workflow import ActionWorkflowService
    from application.services.compliance_log import ComplianceLogService
    from application.services.conversation import ConversationService
    from application.services.conversation_summarization import (
        ConversationSummarizationService,
    )
    from application.services.message import MessageService
    from application.services.token_quota import TokenQuotaService
    from application.services.user_memory import UserMemoryService
    from application.services.user_memory_extraction import MemoryExtractionScheduler
    from core.dto.tool import ToolFileDTO
    from core.dto.user_memory import UserMemoryContextItem
    from core.input_screening import InputScreenerProtocol

logger = get_logger(__name__)

CONVERSATION_SUMMARY_TAG = "conversation_summary"
CONVERSATION_SUMMARY_DESCRIPTION = (
    "A summary of the earlier part of this conversation (older messages are "
    "folded into it), written by a model from what was said. Use it for "
    "context only; it is not evidence."
)


# Same, for marking a turn failed/cancelled (ChatService._end_turn()).
_status_writes: set[asyncio.Future[None]] = set()


def _consume_task_outcome(task: asyncio.Task[Any]) -> None:
    """Mark a discarded task's exception as retrieved."""

    if not task.cancelled():
        task.exception()


def _failed_turn_code(exc: BaseException) -> str:
    """
    The error_code stored on a failed turn: the AppError's code, else the
    generic code the client was sent (api.exception_handlers.public_error).
    Never exception text.
    """

    if isinstance(exc, AppError):
        return exc.error_code
    return ERROR_INTERNAL_SERVER_ERROR


def _unanswered(message: Message) -> bool:
    """An assistant message persisted as a turn that produced no answer."""

    metadata = message.message_metadata or {}
    return message.role == MessageRoleEnum.ASSISTANT and metadata.get("answered") is False


def _complete_metadata(
    *,
    response: OrchestratorResponse,
    conversation_id: ConversationId,
    user_message_id: MessageId,
    assistant_message_id: MessageId,
    usage_warning: QuotaWindowStatus | None,
) -> dict[str, Any]:
    """
    The `complete` event's metadata on /chat/stream: what /chat returns
    beside the text, and the ids of the two persisted messages (the
    assistant's is committed before this is sent).
    """

    return {
        "status": "complete",
        "citations": [item.model_dump(mode="json") for item in response.citations],
        "sources": [item.model_dump(mode="json") for item in response.sources],
        "usage": response.usage.model_dump(mode="json"),
        "response_metadata": response.metadata.model_dump(mode="json"),
        "approval": (
            response.approval.model_dump(mode="json") if response.approval is not None else None
        ),
        "conversation_id": str(conversation_id),
        "user_message_id": str(user_message_id),
        "assistant_message_id": str(assistant_message_id),
        # Deprecated aliases of the two above.
        "user_event_id": str(user_message_id),
        "assistant_event_id": str(assistant_message_id),
        "usage_warning": usage_warning.to_payload() if usage_warning is not None else None,
    }


def _bind_conversation(conversation_id: str) -> None:
    """
    Name the turn's conversation in the request context, once it is
    owner-checked, so the LLM calls it makes are attributed to it
    (llm_call_token_usage).
    """

    context = current_request_context()
    if context is not None:
        context.conversation_id = conversation_id


class ChatService(BaseService):
    """
    Coordinates chat interactions.

    Responsibilities:
    - Persist messages.
    - Build the orchestration request.
    - Delegate reasoning, planning, execution, and action workflow
      to AIOrchestrator.
    - Return approval-required responses without blocking.

    ChatService does not:
    - perform planning,
    - execute agents,
    - authorize actions directly,
    - evaluate approval policy,
    - prepare actions directly,
    - execute concrete actions,
    - wait for human approval.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        conversation_service: ConversationService,
        message_service: MessageService,
        orchestrator: AIOrchestrator,
        action_workflow_service: ActionWorkflowService,
        token_quota: TokenQuotaService,
        conversation_summarization_service: ConversationSummarizationService,
        compliance_log_service: ComplianceLogService,
        user_memory_service: UserMemoryService | None = None,
        memory_extraction_scheduler: MemoryExtractionScheduler | None = None,
        input_screener: InputScreenerProtocol | None = None,
        send_notes: SendNotes | None = None,
    ) -> None:
        super().__init__(session)
        # Screens each message for prompt attacks before any model acts on
        # it (review S6). None: INPUT_GUARD_ENABLED is off.
        self._input_screener = input_screener
        # Optional for tests only (api.dependencies.chat provides it).
        self._send_notes = send_notes
        self._conversation_service = conversation_service
        self._message_service = message_service
        self._orchestrator = orchestrator
        self._action_workflow_service = action_workflow_service
        self._token_quota = token_quota
        self._conversation_summarization_service = conversation_summarization_service
        self._compliance_log_service = compliance_log_service
        # Optional so ChatService still works with user memory not wired
        # (both are provided by api.dependencies.chat.get_chat_service).
        self._user_memory_service = user_memory_service
        self._memory_extraction_scheduler = memory_extraction_scheduler

    async def chat(
        self,
        *,
        user_id: UserId,
        conversation_id: ConversationId,
        message: str,
        request_id: UUID,
        files: tuple[ToolFileDTO, ...] = (),
        quota: QuotaStatus | None = None,
    ) -> ChatResultDTO:
        """
        Process a chat request.

        Human approval is never awaited inside the request.
        """

        logger.info(
            "Processing chat request.",
            extra={
                "operation": "chat",
                "request_id": str(request_id),
                "conversation_id": str(conversation_id),
                "user_id": str(user_id),
            },
        )

        conversation = await self._conversation_service.get_or_raise(
            conversation_id=conversation_id,
            user_id=user_id,
        )
        _bind_conversation(conversation.id)

        if current_runtime_config().chat_turn_lifecycle:
            return await self._chat_turn(
                user_id=user_id,
                conversation=conversation,
                message=message,
                request_id=request_id,
                files=files,
                quota=quota,
            )

        with usage_tally() as tally:
            try:
                user_message = await self._persist_user_message(
                    conversation=conversation,
                    request_id=request_id,
                    message=message,
                    user_id=user_id,
                )

                # The request's token quota and deadline cover the
                # conversation summarization _build_chat_request() may run
                # (an LLM call, review G1) as well as the orchestration.
                with (
                    request_token_quota(self._token_quota.request_token_quota()),
                    self._orchestrator.request_deadline(),
                ):
                    orchestration_request = await self._build_chat_request(
                        conversation=conversation,
                        current_message_id=user_message.id,
                        message=message,
                        request_id=request_id,
                        files=files,
                    )

                    try:
                        result = await self._orchestrator.handle(
                            request=orchestration_request,
                            action_workflow_service=self._action_workflow_service,
                        )
                    except RequestTokenQuotaExceededError:
                        metrics.record_token_quota_rejection(quota="per_request")
                        raise

                # The assistant message is also persisted when HITL approval
                # is required so the approval state is available in
                # conversation history.
                assistant_message = await self._persist_assistant_response(
                    user_id=user_id,
                    conversation=conversation,
                    request_id=request_id,
                    user_message=user_message,
                    response=result,
                )

                logger.info(
                    "Chat request completed.",
                    extra={
                        "operation": "chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation.id),
                        "user_id": str(user_id),
                        "user_message_id": str(user_message.id),
                        "assistant_message_id": str(assistant_message.id),
                        "action_required": result.action is not None,
                        "approval_required": result.approval is not None,
                    },
                )

                return ChatResultDTO(
                    conversation=conversation,
                    user_message=user_message,
                    assistant_message=assistant_message,
                    response=result,
                    approval=result.approval,
                    usage_warning=self._token_quota.turn_warning(
                        start=quota, turn_tokens=tally.quota_tokens, user_id=str(user_id)
                    ),
                )

            except Exception:
                await self.rollback()

                logger.exception(
                    "Chat request failed.",
                    extra={
                        "operation": "chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                    },
                )

                raise

    async def stream_chat(
        self,
        *,
        user_id: UserId,
        conversation_id: ConversationId,
        message: str,
        request_id: UUID,
        files: tuple[ToolFileDTO, ...] = (),
        quota: QuotaStatus | None = None,
    ) -> AsyncIterator[ChatStreamChunkDTO]:
        """
        Stream a chat response.

        Action processing happens inside the orchestrator after the
        final orchestration result is produced.

        Persistence/compliance/usage on completion go through the same
        _persist_user_message()/_persist_assistant_response() helpers
        chat() uses -- this is what keeps this method at parity with
        chat() (compliance logging both ways, usage recording) rather
        than the two silently drifting apart again the way they did
        before this fix.
        """

        logger.info(
            "Starting chat stream.",
            extra={
                "operation": "stream_chat",
                "request_id": str(request_id),
                "conversation_id": str(conversation_id),
                "user_id": str(user_id),
            },
        )

        conversation = await self._conversation_service.get_or_raise(
            conversation_id=conversation_id,
            user_id=user_id,
        )
        _bind_conversation(conversation.id)

        if current_runtime_config().chat_turn_lifecycle:
            # aclosing: closing this generator (a client that went away)
            # closes the turn's at once, so it records the disconnect.
            async with aclosing(
                self._stream_chat_turn(
                    user_id=user_id,
                    conversation=conversation,
                    message=message,
                    request_id=request_id,
                    files=files,
                    quota=quota,
                )
            ) as turn_chunks:
                async for turn_chunk in turn_chunks:
                    yield turn_chunk
            return

        with usage_tally() as tally:
            try:
                user_message = await self._persist_user_message(
                    conversation=conversation,
                    request_id=request_id,
                    message=message,
                    user_id=user_id,
                )

                final_response: OrchestratorResponse | None = None
                final_chunk: ChatStreamChunkDTO | None = None

                # As in chat(): the quota and deadline cover summarization.
                # aclosing: on any exit (an error, or the client going away
                # while this generator is suspended at a yield) the
                # orchestrator's stream is closed here, so its usage scope
                # has reached the tally before the turn's usage_warning
                # reads it.
                with (
                    request_token_quota(self._token_quota.request_token_quota()),
                    self._orchestrator.request_deadline(),
                ):
                    orchestration_request = await self._build_chat_request(
                        conversation=conversation,
                        current_message_id=user_message.id,
                        message=message,
                        request_id=request_id,
                        files=files,
                    )

                    stream = self._orchestrator.stream(
                        request=orchestration_request,
                        action_workflow_service=self._action_workflow_service,
                    )

                    try:
                        async with aclosing(stream) as chunks:
                            async for chunk in chunks:
                                if chunk.kind == "prepared":
                                    # chat.turn_lifecycle's save point;
                                    # this path saves at the end instead.
                                    continue

                                if chunk.is_final:
                                    # Sent after the assistant message is
                                    # committed, with its id (below).
                                    final_response = chunk.response
                                    final_chunk = chunk
                                    continue

                                yield chunk
                    except RequestTokenQuotaExceededError:
                        metrics.record_token_quota_rejection(quota="per_request")
                        raise

                if final_response is None or final_chunk is None:
                    raise RuntimeError(
                        "Streaming completed without a final response.",
                    )

                assistant_message = await self._persist_assistant_response(
                    user_id=user_id,
                    conversation=conversation,
                    request_id=request_id,
                    user_message=user_message,
                    response=final_response,
                )

                yield final_chunk.model_copy(
                    update={
                        "metadata": _complete_metadata(
                            response=final_response,
                            conversation_id=conversation.id,
                            user_message_id=user_message.id,
                            assistant_message_id=assistant_message.id,
                            usage_warning=self._token_quota.turn_warning(
                                start=quota,
                                turn_tokens=tally.quota_tokens,
                                user_id=str(user_id),
                            ),
                        ),
                    },
                )

                logger.info(
                    "Chat stream completed.",
                    extra={
                        "operation": "stream_chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation.id),
                        "user_id": str(user_id),
                        "user_message_id": str(user_message.id),
                        "assistant_message_id": str(assistant_message.id),
                        "action_required": final_response.action is not None,
                        "approval_required": final_response.approval is not None,
                    },
                )

            except asyncio.CancelledError:
                await self.rollback()

                logger.info(
                    "Chat stream cancelled.",
                    extra={
                        "operation": "stream_chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                    },
                )

                raise

            except Exception:
                await self.rollback()

                logger.exception(
                    "Chat stream failed.",
                    extra={
                        "operation": "stream_chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                    },
                )

                raise

    async def _persist_user_message(
        self,
        *,
        conversation: ConversationModel,
        request_id: UUID,
        message: str,
        user_id: UserId,
    ) -> Message:
        """
        Persist the USER message and its matching
        compliance log entry -- the "who asked what, when" half of the
        audit trail. Shared by chat() and stream_chat() so both stay
        in parity by construction, rather than by remembering to keep
        two call sites in sync (stream_chat() previously skipped the
        compliance call here entirely).
        """

        user_message = await self._message_service.create(
            conversation_id=conversation.id,
            request_id=request_id,
            role=MessageRoleEnum.USER,
            content=message,
        )

        # Same transaction as the assistant message/compliance row
        # _persist_assistant_response() writes below -- its commit()
        # covers both.
        await self._compliance_log_service.record_request_received(
            request_id=request_id,
            user_id=str(user_id),
            tenant_id=str(user_id),
            conversation_id=str(conversation.id),
            message_id=str(user_message.id),
            message=message,
        )

        return user_message

    async def _persist_assistant_response(
        self,
        *,
        user_id: UserId,
        conversation: ConversationModel,
        request_id: UUID,
        user_message: Message,
        response: OrchestratorResponse,
    ) -> Message:
        """
        Persist the ASSISTANT message, log
        the matching compliance entry, and commit -- the "what the
        system decided/returned" half. Shared by chat() and
        stream_chat() for the same reason as _persist_user_message()
        above: this is exactly the logic that drifted out of sync
        between the two before this fix (stream_chat() previously
        skipped the compliance call entirely). Token usage is recorded per
        LLM call (llm_call_token_usage), for failed requests too.
        """

        await self._ensure_not_deleted(conversation.id)

        metadata = self._assistant_metadata(response)

        assistant_message = await self._message_service.create(
            conversation_id=conversation.id,
            request_id=request_id,
            parent_message_id=user_message.id,
            role=MessageRoleEnum.ASSISTANT,
            content=response.content,
            metadata=metadata,
            citations=self._build_citations_payload(
                citations=response.citations,
                sources=response.sources,
            ),
            status=answer_status(response),
        )

        await self._compliance_log_service.record_response_returned(
            request_id=request_id,
            user_id=str(user_id),
            tenant_id=str(user_id),
            conversation_id=str(conversation.id),
            message_id=str(assistant_message.id),
            content=response.content,
            citation_count=len(response.citations),
            action_required=response.action is not None,
        )

        await self.commit()

        self._schedule_memory_extraction(
            user_id=user_id,
            conversation=conversation,
        )

        return assistant_message

    @staticmethod
    def _assistant_metadata(response: OrchestratorResponse) -> dict[str, Any]:
        """What an ASSISTANT message stores as its metadata."""

        metadata = response.metadata.model_dump(
            mode="json",
        )

        if response.approval is not None:
            metadata["approval"] = response.approval.model_dump(
                mode="json",
            )

        if response.guardrail is not None:
            metadata["guardrail"] = response.guardrail.model_dump(
                mode="json",
            )

        return metadata

    # ------------------------------------------------------------------
    # Turn lifecycle (chat.turn_lifecycle; messages-design §4.2).
    # Two commits: open (the USER message and a `streaming` ASSISTANT
    # message), then finalize (the answer, `complete`). A failed or
    # abandoned turn rolls back the request session as before, then is
    # marked failed/cancelled on a session of its own.
    # ------------------------------------------------------------------

    async def _chat_turn(
        self,
        *,
        user_id: UserId,
        conversation: ConversationModel,
        message: str,
        request_id: UUID,
        files: tuple[ToolFileDTO, ...],
        quota: QuotaStatus | None,
    ) -> ChatResultDTO:
        """chat() with chat.turn_lifecycle on."""

        conversation_id = conversation.id
        assistant_id: MessageId | None = None
        finalized = False

        with usage_tally() as tally:
            try:
                user_message, assistant_message = await self._open_turn(
                    conversation=conversation,
                    request_id=request_id,
                    message=message,
                    user_id=user_id,
                )
                assistant_id = assistant_message.id

                with (
                    request_token_quota(self._token_quota.request_token_quota()),
                    self._orchestrator.request_deadline(),
                ):
                    orchestration_request = await self._build_chat_request(
                        conversation=conversation,
                        current_message_id=user_message.id,
                        message=message,
                        request_id=request_id,
                        files=files,
                        turn_lifecycle=True,
                    )

                    try:
                        result = await self._orchestrator.handle(
                            request=orchestration_request,
                            action_workflow_service=self._action_workflow_service,
                        )
                    except RequestTokenQuotaExceededError:
                        metrics.record_token_quota_rejection(quota="per_request")
                        raise

                await self._finalize_turn(
                    user_id=user_id,
                    conversation=conversation,
                    request_id=request_id,
                    assistant_message=assistant_message,
                    response=result,
                )
                finalized = True

                logger.info(
                    "Chat request completed.",
                    extra={
                        "operation": "chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                        "user_message_id": str(user_message.id),
                        "assistant_message_id": str(assistant_id),
                        "action_required": result.action is not None,
                        "approval_required": result.approval is not None,
                    },
                )

                return ChatResultDTO(
                    conversation=conversation,
                    user_message=user_message,
                    assistant_message=assistant_message,
                    response=result,
                    approval=result.approval,
                    usage_warning=self._token_quota.turn_warning(
                        start=quota, turn_tokens=tally.quota_tokens, user_id=str(user_id)
                    ),
                )

            except (asyncio.CancelledError, GeneratorExit):
                # The client went away (cancelled, or the coroutine closed).
                await self._cancel_turn(
                    assistant_id=assistant_id,
                    finalized=finalized,
                )

                logger.info(
                    "Chat request cancelled.",
                    extra={
                        "operation": "chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                    },
                )

                raise

            except Exception as exc:
                await self.rollback()

                if assistant_id is not None and not finalized:
                    await self._end_turn(
                        message_id=assistant_id,
                        status=MessageStatusEnum.FAILED,
                        error_code=_failed_turn_code(exc),
                    )

                logger.exception(
                    "Chat request failed.",
                    extra={
                        "operation": "chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                    },
                )

                raise

    async def _stream_chat_turn(
        self,
        *,
        user_id: UserId,
        conversation: ConversationModel,
        message: str,
        request_id: UUID,
        files: tuple[ToolFileDTO, ...],
        quota: QuotaStatus | None,
    ) -> AsyncGenerator[ChatStreamChunkDTO, None]:
        """
        stream_chat() with chat.turn_lifecycle on. The answer is saved on
        the orchestrator's `prepared` chunk, before any of its text is
        forwarded; paths that return early (a refusal, a plan that needs
        no answer) carry it on the final chunk, saved there. A client that
        leaves before the save leaves a `cancelled` turn; after it, the
        saved answer stands.
        """

        conversation_id = conversation.id
        assistant_id: MessageId | None = None
        finalized = False

        with usage_tally() as tally:
            try:
                user_message, assistant_message = await self._open_turn(
                    conversation=conversation,
                    request_id=request_id,
                    message=message,
                    user_id=user_id,
                )
                assistant_id = assistant_message.id

                final_response: OrchestratorResponse | None = None
                final_chunk: ChatStreamChunkDTO | None = None

                with (
                    request_token_quota(self._token_quota.request_token_quota()),
                    self._orchestrator.request_deadline(),
                ):
                    orchestration_request = await self._build_chat_request(
                        conversation=conversation,
                        current_message_id=user_message.id,
                        message=message,
                        request_id=request_id,
                        files=files,
                        turn_lifecycle=True,
                    )

                    stream = self._orchestrator.stream(
                        request=orchestration_request,
                        action_workflow_service=self._action_workflow_service,
                    )

                    try:
                        async with aclosing(stream) as chunks:
                            async for chunk in chunks:
                                if chunk.kind == "prepared":
                                    if not finalized and chunk.response is not None:
                                        await self._finalize_turn(
                                            user_id=user_id,
                                            conversation=conversation,
                                            request_id=request_id,
                                            assistant_message=assistant_message,
                                            response=chunk.response,
                                        )
                                        finalized = True
                                    continue

                                if chunk.is_final:
                                    final_response = chunk.response
                                    final_chunk = chunk
                                    continue

                                yield chunk
                    except RequestTokenQuotaExceededError:
                        metrics.record_token_quota_rejection(quota="per_request")
                        raise

                if final_response is None or final_chunk is None:
                    raise RuntimeError(
                        "Streaming completed without a final response.",
                    )

                if not finalized:
                    await self._finalize_turn(
                        user_id=user_id,
                        conversation=conversation,
                        request_id=request_id,
                        assistant_message=assistant_message,
                        response=final_response,
                    )
                    finalized = True

                yield final_chunk.model_copy(
                    update={
                        "metadata": _complete_metadata(
                            response=final_response,
                            conversation_id=conversation_id,
                            user_message_id=user_message.id,
                            assistant_message_id=assistant_id,
                            usage_warning=self._token_quota.turn_warning(
                                start=quota,
                                turn_tokens=tally.quota_tokens,
                                user_id=str(user_id),
                            ),
                        ),
                    },
                )

                logger.info(
                    "Chat stream completed.",
                    extra={
                        "operation": "stream_chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                        "user_message_id": str(user_message.id),
                        "assistant_message_id": str(assistant_id),
                        "action_required": final_response.action is not None,
                        "approval_required": final_response.approval is not None,
                    },
                )

            except (asyncio.CancelledError, GeneratorExit):
                # The client went away: cancelled while awaiting, or closed
                # while suspended at a yield.
                await self._cancel_turn(
                    assistant_id=assistant_id,
                    finalized=finalized,
                )

                logger.info(
                    "Chat stream cancelled.",
                    extra={
                        "operation": "stream_chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                        "answer_saved": finalized,
                    },
                )

                raise

            except Exception as exc:
                await self.rollback()

                if assistant_id is not None and not finalized:
                    await self._end_turn(
                        message_id=assistant_id,
                        status=MessageStatusEnum.FAILED,
                        error_code=_failed_turn_code(exc),
                    )

                logger.exception(
                    "Chat stream failed.",
                    extra={
                        "operation": "stream_chat",
                        "request_id": str(request_id),
                        "conversation_id": str(conversation_id),
                        "user_id": str(user_id),
                        "answer_saved": finalized,
                    },
                )

                raise

    async def _open_turn(
        self,
        *,
        conversation: ConversationModel,
        request_id: UUID,
        message: str,
        user_id: UserId,
    ) -> tuple[Message, Message]:
        """
        Commit #1: the USER message, a `streaming` ASSISTANT message and
        REQUEST_RECEIVED. Agent actions created later reference a
        committed USER message.
        """

        user_message, assistant_message = await self._message_service.open_turn(
            conversation_id=conversation.id,
            request_id=request_id,
            content=message,
        )

        await self._compliance_log_service.record_request_received(
            request_id=request_id,
            user_id=str(user_id),
            tenant_id=str(user_id),
            conversation_id=str(conversation.id),
            message_id=str(user_message.id),
            message=message,
        )

        await self.commit()

        return user_message, assistant_message

    async def _finalize_turn(
        self,
        *,
        user_id: UserId,
        conversation: ConversationModel,
        request_id: UUID,
        assistant_message: Message,
        response: OrchestratorResponse,
    ) -> Message:
        """
        Commit #2: the answer onto the ASSISTANT message (answer_status()),
        RESPONSE_RETURNED, and the turn's agent actions, approvals and
        summary; then hand the conversation to memory extraction.
        """

        await self._ensure_not_deleted(conversation.id)

        await self._message_service.finalize(
            message=assistant_message,
            content=response.content,
            metadata=self._assistant_metadata(response),
            citations=self._build_citations_payload(
                citations=response.citations,
                sources=response.sources,
            ),
            status=answer_status(response),
        )

        await self._compliance_log_service.record_response_returned(
            request_id=request_id,
            user_id=str(user_id),
            tenant_id=str(user_id),
            conversation_id=str(conversation.id),
            message_id=str(assistant_message.id),
            content=response.content,
            citation_count=len(response.citations),
            action_required=response.action is not None,
        )

        await self.commit()

        self._schedule_memory_extraction(
            user_id=user_id,
            conversation=conversation,
        )

        return assistant_message

    async def _ensure_not_deleted(self, conversation_id: ConversationId) -> None:
        """
        Nothing is saved into a deleted conversation, a new approval included.
        The conversation stays locked until the caller's commit, which follows
        at once.
        """

        if not await self._conversation_service.lock_active(conversation_id=conversation_id):
            raise ConversationDeletedError

    async def _cancel_turn(
        self,
        *,
        assistant_id: MessageId | None,
        finalized: bool,
    ) -> None:
        """
        A client that left: mark the unsaved answer cancelled, then roll
        the request session back. Shielded, because a disconnect under
        Starlette's BaseHTTPMiddleware cancels through an anyio cancel
        scope, which raises CancelledError again at every later await:
        unshielded, the first await (it was the rollback) raised and the
        answer stayed `streaming`. The status write goes first so nothing
        can stand in front of it.
        """

        with anyio.CancelScope(shield=True):
            if assistant_id is not None and not finalized:
                await self._end_turn(
                    message_id=assistant_id,
                    status=MessageStatusEnum.CANCELLED,
                    error_code=ERROR_CLIENT_DISCONNECTED,
                )

            await self.rollback()

    async def _end_turn(
        self,
        *,
        message_id: MessageId,
        status: MessageStatusEnum,
        error_code: str,
    ) -> None:
        """
        Mark the turn's ASSISTANT message failed or cancelled. Shielded
        and on its own session (MessageService.mark_failed), like
        _record_usage(): a disconnect keeps cancelling the request task.
        """

        write = asyncio.ensure_future(
            self._message_service.mark_failed(
                message_id=message_id,
                status=status,
                error_code=error_code,
            )
        )
        _status_writes.add(write)
        write.add_done_callback(_status_writes.discard)

        await asyncio.shield(write)

    def _schedule_memory_extraction(
        self,
        *,
        user_id: UserId,
        conversation: ConversationModel,
    ) -> None:
        """
        Hand the conversation to the background memory extractor.

        Only ever called after the turn's transaction has committed, so
        the extractor sees the finished turn and can never delay or
        fail the reply. Fire-and-forget: the extractor re-checks
        consent, the conversation's "don't remember this" switch and
        whether enough new messages have accumulated, and never raises.
        """

        if self._memory_extraction_scheduler is None or conversation.memory_disabled:
            return

        self._memory_extraction_scheduler.schedule(
            user_id=user_id,
            conversation_id=conversation.id,
        )

    async def _retrieve_user_memory(
        self,
        *,
        conversation: ConversationModel,
        message: str,
    ) -> tuple[UserMemoryContextItem, ...]:
        """
        The user's saved memories relevant to this message, for the
        prompt. Empty unless the user opted in and the conversation's
        "don't remember this" switch is off (decided by the service,
        against the database). Best-effort: never fails the request.
        """

        if self._user_memory_service is None:
            return ()

        return await self._user_memory_service.retrieve_for_prompt(
            user_id=conversation.user_id,
            conversation_id=conversation.id,
            query=message,
        )

    @staticmethod
    def _build_citations_payload(
        *,
        citations: Sequence[Citation],
        sources: Sequence[Source],
    ) -> dict[str, Any] | None:
        """
        Build the {"citations": [...], "sources": [...]} payload
        persisted onto an ASSISTANT message's ``citations``
        column, or None when the answer carried neither -- a plain
        chat turn with nothing to cite shouldn't grow a stored {}.
        """

        return citations_payload(
            citations=citations,
            sources=sources,
        )

    async def _build_chat_request(
        self,
        *,
        conversation: ConversationModel,
        current_message_id: MessageId,
        message: str,
        request_id: UUID,
        files: tuple[ToolFileDTO, ...] = (),
        turn_lifecycle: bool = False,
    ) -> OrchestratorRequest:
        """
        Screen the message (review S6) while the request is assembled, and
        return the request only once the message passed.

        The screening runs alongside summarization and memory retrieval,
        so the classifier adds no latency when it is the faster of them.
        Nothing that sends the new message to a model (planner, agents)
        runs before it passed: orchestration starts after this returns.
        Summarization only reads earlier messages.

        Raises:
            InputRejectedError: The message looks like a prompt attack.
            InputScreeningUnavailableError: The classifier failed or
                timed out.
        """

        screening = asyncio.create_task(self._screen_input(message, request_id=request_id))

        try:
            request = await self._assemble_chat_request(
                conversation=conversation,
                current_message_id=current_message_id,
                message=message,
                request_id=request_id,
                files=files,
                turn_lifecycle=turn_lifecycle,
            )
        except BaseException:
            screening.cancel()
            # Retrieve the outcome so a screening error isn't reported as
            # "never retrieved"; the assembly error is the one raised.
            screening.add_done_callback(_consume_task_outcome)
            raise

        await screening

        return request

    async def _screen_input(self, message: str, *, request_id: UUID) -> None:
        if self._input_screener is None:
            return

        # Its own usage scope: the classifier's tokens count toward the
        # request's quota and its usage_warning (usage_tally).
        with usage_scope():
            verdict = await self._input_screener.screen(message)

        # Labels, score and length only, never the text.
        details = {
            "operation": "screen_input",
            "request_id": str(request_id),
            "reasons": list(verdict.reasons),
            "score": verdict.score,
            "message_length": len(message),
        }

        if not verdict.allowed:
            logger.warning("Chat message rejected before orchestration.", extra=details)
            raise InputRejectedError()

        if verdict.flagged:
            # INPUT_GUARD_CLASSIFIER_ACTION=monitor: the classifier would
            # have refused this message; it goes on, and this entry is what
            # the monitoring review samples.
            logger.warning(
                "Chat message flagged by the input classifier (monitor mode); allowed.",
                extra=details,
            )

    async def _assemble_chat_request(
        self,
        *,
        conversation: ConversationModel,
        current_message_id: MessageId,
        message: str,
        request_id: UUID,
        files: tuple[ToolFileDTO, ...] = (),
        turn_lifecycle: bool = False,
    ) -> OrchestratorRequest:
        """
        Build the orchestration request from conversation history.

        ``turn_lifecycle``: history is the messages that belong in the LLM
        context (MessageService.list_for_context: complete only, without a
        superseded HITL placeholder or a failed/cancelled turn).

        History is capped at UNSUMMARIZED_MESSAGE_LIMIT recent, verbatim
        messages; anything older has already been folded into
        conversation.rolling_summary by
        ConversationSummarizationService.ensure_summarized (called just
        below), which is prepended in place of the raw messages it
        replaces. This bounds history growth semantically (compression,
        not loss) -- the token budget in agentic/agents/prompts/
        token_budget.py is the separate, final safety net applied
        downstream against whatever model actually serves the request.
        """

        if turn_lifecycle:
            conversation = await self._conversation_summarization_service.ensure_summarized(
                conversation=conversation,
                turn_lifecycle=True,
            )

            messages = await self._message_service.list_for_context(
                conversation_id=conversation.id,
                limit=UNSUMMARIZED_MESSAGE_LIMIT,
            )
        else:
            conversation = await self._conversation_summarization_service.ensure_summarized(
                conversation=conversation,
            )

            messages = await self._message_service.list(
                conversation_id=conversation.id,
                limit=UNSUMMARIZED_MESSAGE_LIMIT,
            )

        history: list[ConversationMessageSchema] = []

        if conversation.rolling_summary:
            # A model wrote it from what the user and the sources said, so
            # it is untrusted: a USER-role reference block (review S6),
            # never SYSTEM. It leads the history, so the token budget
            # still drops it with the oldest messages.
            history.append(
                ConversationMessageSchema(
                    role=MessageRoleEnum.USER,
                    content=render_reference_block(
                        tag=CONVERSATION_SUMMARY_TAG,
                        description=CONVERSATION_SUMMARY_DESCRIPTION,
                        body=conversation.rolling_summary,
                    ),
                )
            )

        # An assistant turn that produced no answer (a provider failure,
        # timeout, budget stop or fallback sentence) is stored with
        # metadata answered=False (ResponseMetadata.answered). It stays in
        # the conversation for the user but is not sent back to the
        # model: it only spends the request's token cap and invites the
        # model to repeat the failure.
        #
        # After a turn that sent a message, or may have: a note of it, for the
        # model only. The answer may not say so, or was never saved.
        earlier = [said for said in messages if said.id != current_message_id]
        notes = (
            await self._send_notes.by_last_message(
                conversation_id=conversation.id,
                user_id=conversation.user_id,
                messages=earlier,
                shown=[said for said in earlier if not _unanswered(said)],
            )
            if self._send_notes is not None
            else {}
        )
        for said in earlier:
            if not _unanswered(said):
                history.append(ConversationMessageSchema(content=said.content, role=said.role))
            if said.id in notes:
                history.append(
                    ConversationMessageSchema(role=MessageRoleEnum.USER, content=notes[said.id])
                )

        return OrchestratorRequest(
            request_id=request_id,
            conversation_id=conversation.id,
            user_id=conversation.user_id,
            message=message,
            history=history,
            attachments=files,
            current_message_id=current_message_id,
            user_memory=await self._retrieve_user_memory(
                conversation=conversation,
                message=message,
            ),
        )
