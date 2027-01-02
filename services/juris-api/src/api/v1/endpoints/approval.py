"""
Approval API routes.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, status

from adapters.observability.logger import get_logger
from api.dependencies.approval import get_approval_draft_service, get_approval_lifecycle_service
from api.dependencies.auth import get_current_user
from api.dependencies.authorization import require_generate
from api.dependencies.hitl_resume import (
    get_hitl_resume_service,
    get_send_confirmation_service,
)
from api.schemas.approval import (
    ApprovalAnswerRequest,
    ApprovalDecisionRequest,
    ApprovalDraftResponse,
    ApprovalQuestionResponse,
    ApprovalResponse,
    ApprovalResumeRequest,
)
from api.schemas.chat import UsageWarning
from api.utilities.api_response import ApiResponse
from application.services.approval_draft import ApprovalDraftService
from application.services.approval_lifecycle import ApprovalLifecycleService
from application.services.hitl_resume import HitlResumeResult, HitlResumeService
from application.services.send_confirmation import SendConfirmationService
from core.dto.approval import ApprovalDecisionRequestDTO, ApprovalResponseDTO
from core.exceptions.authorization import AuthorizationError
from core.models.response import ApiResponseModel

logger = get_logger(__name__)


def _approval_response(approval: ApprovalResponseDTO, resume: HitlResumeResult) -> ApprovalResponse:
    return ApprovalResponse.model_validate(approval, from_attributes=True).model_copy(
        update={
            "resume_status": resume.status,
            "send_outcome": resume.send_outcome,
            "can_retry": resume.can_retry,
            "not_sent_reason": resume.not_sent_reason,
            "retry_at": resume.retry_at,
            "can_renew": resume.can_renew,
            "usage_warning": (
                UsageWarning.model_validate(resume.usage_warning.to_payload())
                if resume.usage_warning is not None
                else None
            ),
        },
    )


router = APIRouter(
    prefix="/approvals",
    tags=["Approvals"],
)


@router.get(
    "/{approval_id}/draft",
    response_model=ApiResponseModel[ApprovalDraftResponse],
    summary="Show the message an approval is for",
    status_code=status.HTTP_200_OK,
)
async def get_approval_draft(
    approval_id: str,
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    service: ApprovalDraftService = Depends(get_approval_draft_service),
) -> ApiResponse:
    """
    The message as it would be sent, for the user who asked for it: while the
    approval waits for a decision, and while an approved message can still be
    sent (then with the user's edits).

    403 for anyone else, 404 for an unknown id, 410 when the approval has
    expired, 409 APPROVAL_ALREADY_DECIDED when there is nothing left to send,
    409 APPROVAL_CONVERSATION_DELETED when the conversation was deleted.
    """

    draft = await service.for_user(approval_id=approval_id, user_id=current_user.id)
    return ApiResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        data=ApprovalDraftResponse.model_validate(draft, from_attributes=True),
        # Message text: neither the browser nor a proxy keeps it.
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/{approval_id}/confirmation",
    response_model=ApiResponseModel[ApprovalQuestionResponse],
    summary="Show Google's question about an approved email",
)
async def get_approval_confirmation(
    approval_id: str,
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    service: SendConfirmationService = Depends(get_send_confirmation_service),
) -> ApiResponse:
    """
    Google asks the user before it sends an email to someone else. Only for the
    user who approved it, as long as `send_outcome` is `needs_confirmation`
    (409 APPROVAL_NOTHING_TO_CONFIRM otherwise). 503 CONNECTIONS_UNAVAILABLE
    if it can't be loaded right now.
    """

    question = await service.show(approval_id=approval_id, user_id=current_user.id)
    return ApiResponse(
        data=ApprovalQuestionResponse.model_validate(question, from_attributes=True),
        headers={"Cache-Control": "no-store"},
    )


@router.post(
    "/{approval_id}/confirmation",
    response_model=ApiResponseModel[ApprovalResponse],
    summary="Answer Google's question about an approved email",
)
async def answer_approval_confirmation(
    approval_id: str,
    request: ApprovalAnswerRequest,
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    service: ApprovalLifecycleService = Depends(get_approval_lifecycle_service),
    confirmations: SendConfirmationService = Depends(get_send_confirmation_service),
) -> ApiResponse:
    """
    The user's own answer, counted once: 409 APPROVAL_NOTHING_TO_CONFIRM for a
    second one. After "allow" the email is sent and the conversation goes on;
    `send_outcome` says how it went, and stays `needs_confirmation` when the
    answer could not be passed on, with the reason.
    """

    answered = await confirmations.answer(
        approval_id=approval_id,
        user_id=current_user.id,
        allow=request.allow,
        roles=(current_user.role,),
    )
    approval = await service.get(approval_id, user_id=current_user.id)
    return ApiResponse(data=_approval_response(approval, answered))


@router.post(
    "/{approval_id}/renew",
    response_model=ApiResponseModel[ApprovalResponse],
    summary="Review an unsent email again with a new approval",
)
async def renew_approval(
    approval_id: str,
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    service: ApprovalLifecycleService = Depends(get_approval_lifecycle_service),
) -> ApiResponse:
    """
    For a message that wasn't sent because its Gmail connection ended or changed
    (`can_renew`). The answer is a new approval of the same message, which waits
    for a decision; the old one is cancelled. Sends nothing. 409
    APPROVAL_RENEWAL_NOT_ALLOWED for any other.
    """

    renewed = await service.renew(approval_id=approval_id, user_id=current_user.id)
    return ApiResponse(data=ApprovalResponse.model_validate(renewed, from_attributes=True))


@router.post(
    "/{approval_id}",
    response_model=ApiResponseModel[ApprovalResponse],
    summary="Process approval request",
    status_code=status.HTTP_200_OK,
)
async def process_approval(
    approval_id: str,
    request: ApprovalDecisionRequest,
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    service: ApprovalLifecycleService = Depends(
        get_approval_lifecycle_service,
    ),
    hitl_resume_service: HitlResumeService = Depends(
        get_hitl_resume_service,
    ),
) -> ApiResponse:
    """
    Process a human decision for an approval request.

    The decision is committed first (ApprovalLifecycleService). An
    APPROVE/REJECT decision then resumes the paused execution
    (HitlResumeService); a resume failure never rolls back or hides the
    committed decision. The response reports how the conversation went on
    in ``resume_status``, and what happened to an approved message in
    ``send_outcome``.

    APPROVE and EDIT need the ``draft_fingerprint`` of the message the user was
    shown (422 without it). 409 APPROVAL_DRAFT_CHANGED if the message is another
    one by now, 422 APPROVAL_DRAFT_INVALID if an edit can't be sent: nothing is
    decided then.
    """

    logger.info(
        "Processing approval request.",
        extra={
            "operation": "process_approval",
            "approval_id": approval_id,
            "decision": request.decision.value,
            "user_id": str(current_user.id),
        },
    )

    try:
        result = await service.process(
            approval_id=approval_id,
            request=ApprovalDecisionRequestDTO(
                decision=request.decision,
                edited_payload=request.edited_payload,
                decision_reason=request.decision_reason,
                draft_fingerprint=request.draft_fingerprint,
            ),
            user_id=current_user.id,
        )

        resume = await hitl_resume_service.resume_after_decision(
            approval_id=result.approval_id,
            agent_action_id=result.agent_action_id,
            decision_type=result.decision_type,
            decided_at=result.decided_at,
            roles=(current_user.role,),
            edited_payload=result.edited_payload,
        )

        return ApiResponse(
            success=True,
            status_code=status.HTTP_200_OK,
            data=_approval_response(result, resume),
        )

    except AuthorizationError:
        logger.warning(
            "Approval request could not be processed.",
            extra={
                "operation": "process_approval",
                "approval_id": approval_id,
                "decision": request.decision.value,
                "user_id": str(current_user.id),
            },
            exc_info=True,
        )
        raise

    except Exception:
        logger.exception(
            "Approval request processing failed.",
            extra={
                "operation": "process_approval",
                "approval_id": approval_id,
                "decision": request.decision.value,
                "user_id": str(current_user.id),
            },
        )
        raise


@router.post(
    "/{approval_id}/resume",
    response_model=ApiResponseModel[ApprovalResponse],
    summary="Retry resuming a decided approval",
    status_code=status.HTTP_200_OK,
)
async def retry_approval_resume(
    approval_id: str,
    _query: Annotated[ApprovalResumeRequest, Query()],
    _body: Annotated[ApprovalResumeRequest | None, Body()] = None,
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    service: ApprovalLifecycleService = Depends(
        get_approval_lifecycle_service,
    ),
    hitl_resume_service: HitlResumeService = Depends(
        get_hitl_resume_service,
    ),
    confirmations: SendConfirmationService = Depends(get_send_confirmation_service),
) -> ApiResponse:
    """
    Retry the resume of an approval that was decided but whose
    conversation never continued (the resume failed, or the server
    stopped before it finished). For an email from the user's own Gmail whose
    end isn't known it asks the gateway how it ended, and sends nothing.

    Only the approval's requester may retry (403 otherwise, 404 for an
    unknown id). An approved message that was never sent is sent now; one
    that was sent is not sent again, only the conversation continues.

    409, sending nothing:
    APPROVAL_OUTCOME_UNKNOWN: the message may already have been sent.
    APPROVAL_RESUME_IN_PROGRESS: it is being sent or resumed right now.
    APPROVAL_SEND_EXPIRED: it was never sent, and was approved too long ago.
    APPROVAL_RESUME_NOT_ALLOWED: not decided yet, or already finished.
    APPROVAL_CONVERSATION_DELETED: its conversation was deleted.

    422 for any parameter: there is no way to force it.
    """

    logger.info(
        "Retrying approval resume.",
        extra={
            "operation": "retry_approval_resume",
            "approval_id": approval_id,
            "user_id": str(current_user.id),
        },
    )

    approval = await service.get(
        approval_id,
        user_id=current_user.id,
    )

    roles = (current_user.role,)
    resume = await confirmations.settle(
        approval_id=approval_id, user_id=current_user.id, roles=roles
    ) or await hitl_resume_service.retry(approval=approval, roles=roles)

    return ApiResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        data=_approval_response(approval, resume),
    )
