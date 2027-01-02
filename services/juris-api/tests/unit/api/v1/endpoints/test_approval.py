"""
Unit tests for approval API routes.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from api.schemas.approval import ApprovalDecisionRequest
from api.v1.endpoints.approval import process_approval
from application.services.approval_lifecycle import ApprovalLifecycleService
from application.services.hitl_resume import HitlResumeResult, HitlResumeService
from core.dto.approval import ApprovalDecisionRequestDTO
from core.enums import (
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    SendOutcomeEnum,
)
from core.exceptions.authorization import AuthorizationError
from core.quota import QuotaWindowStatus

DECIDED_AT = datetime(2026, 1, 1, 0, 5, tzinfo=UTC)


def build_current_user() -> SimpleNamespace:
    """
    Build a minimal authenticated user for route tests.
    """

    return SimpleNamespace(
        id="user-123",
        role="member",
    )


def build_approval_result() -> SimpleNamespace:
    """
    Build a minimal approval entity for response serialization.
    """

    return SimpleNamespace(
        id="approval-123",
        approval_id="approval-123",
        agent_action_id="action-123",
        requested_by="user-123",
        status=ApprovalStatusEnum.APPROVED,
        decision_type=ApprovalDecisionEnum.APPROVE,
        edited_payload=None,
        decided_at=DECIDED_AT,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        expires_at=datetime(2026, 1, 1, 0, 15, tzinfo=UTC),
    )


def build_hitl_resume_service() -> MagicMock:
    """
    Build a mocked HitlResumeService for route tests.
    """

    service = MagicMock(spec=HitlResumeService)
    service.resume_after_decision = AsyncMock(
        return_value=HitlResumeResult(
            status=HitlResumeStatusEnum.COMPLETED,
            send_outcome=SendOutcomeEnum.SENT,
            usage_warning=QuotaWindowStatus(
                window="daily",
                used=1_700_000,
                limit=2_000_000,
                resets_at=datetime(2026, 1, 1, 18, 30, tzinfo=UTC),
            ),
        )
    )
    return service


@pytest.mark.asyncio
async def test_process_approval_returns_success_response() -> None:
    """
    It should process an approval and return a successful response.
    """

    service = MagicMock(
        spec=ApprovalLifecycleService,
    )
    service.process = AsyncMock(
        return_value=build_approval_result(),
    )

    current_user = build_current_user()

    request = ApprovalDecisionRequest(
        decision=ApprovalDecisionEnum.APPROVE,
        draft_fingerprint="f" * 64,
        edited_payload=None,
        decision_reason="Approved by reviewer.",
    )

    hitl_resume_service = build_hitl_resume_service()

    result = await process_approval(
        approval_id="approval-123",
        request=request,
        current_user=current_user,
        service=service,
        hitl_resume_service=hitl_resume_service,
    )

    assert result.status_code == 200

    result = json.loads(result.body)

    assert result["success"] is True
    assert result["data"]["approval_id"] == "approval-123"
    assert result["data"]["status"] == "approved"
    assert result["data"]["resume_status"] == "completed"
    assert result["data"]["send_outcome"] == "sent"
    assert result["data"]["can_retry"] is False
    # The resumed turn's warning, as a chat turn carries it.
    assert result["data"]["usage_warning"] == {
        "quota_window": "daily",
        "used": 1_700_000,
        "limit": 2_000_000,
        "resets_at": "2026-01-01T18:30:00Z",
    }

    service.process.assert_awaited_once()

    hitl_resume_service.resume_after_decision.assert_awaited_once_with(
        approval_id="approval-123",
        agent_action_id="action-123",
        decision_type=ApprovalDecisionEnum.APPROVE,
        decided_at=DECIDED_AT,
        roles=("member",),
        edited_payload=None,
    )

    call = service.process.await_args

    assert call.kwargs["approval_id"] == "approval-123"
    assert call.kwargs["user_id"] == current_user.id

    decision_request = call.kwargs["request"]

    assert isinstance(
        decision_request,
        ApprovalDecisionRequestDTO,
    )

    assert decision_request.decision == request.decision
    assert decision_request.edited_payload == request.edited_payload
    assert decision_request.decision_reason == request.decision_reason


@pytest.mark.asyncio
async def test_process_approval_passes_edited_payload() -> None:
    """
    It should preserve an edited payload when processing approval.
    """

    service = MagicMock(
        spec=ApprovalLifecycleService,
    )
    service.process = AsyncMock(
        return_value=build_approval_result(),
    )

    current_user = build_current_user()

    edited_payload = {
        "recipient": "updated@example.com",
        "subject": "Updated subject",
    }

    request = ApprovalDecisionRequest(
        decision=ApprovalDecisionEnum.APPROVE,
        draft_fingerprint="f" * 64,
        edited_payload=edited_payload,
        decision_reason="Updated before approval.",
    )

    await process_approval(
        approval_id="approval-123",
        request=request,
        current_user=current_user,
        service=service,
        hitl_resume_service=build_hitl_resume_service(),
    )

    decision_request = service.process.await_args.kwargs["request"]

    assert decision_request.edited_payload == edited_payload
    assert decision_request.decision == request.decision
    assert decision_request.decision_reason == request.decision_reason


@pytest.mark.asyncio
async def test_process_approval_propagates_authorization_error() -> None:
    """
    It should propagate AuthorizationError from the service.
    """

    service = MagicMock(
        spec=ApprovalLifecycleService,
    )
    service.process = AsyncMock(
        side_effect=AuthorizationError(
            "Approval action is not authorized.",
        ),
    )

    current_user = build_current_user()

    request = ApprovalDecisionRequest(
        decision=ApprovalDecisionEnum.APPROVE,
        draft_fingerprint="f" * 64,
        edited_payload=None,
        decision_reason="Approved.",
    )

    with pytest.raises(
        AuthorizationError,
        match="Approval action is not authorized.",
    ):
        await process_approval(
            approval_id="approval-123",
            request=request,
            current_user=current_user,
            service=service,
        )

    service.process.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_approval_propagates_unexpected_error() -> None:
    """
    It should propagate unexpected service failures.
    """

    service = MagicMock(
        spec=ApprovalLifecycleService,
    )
    service.process = AsyncMock(
        side_effect=RuntimeError(
            "Database unavailable.",
        ),
    )

    current_user = build_current_user()

    request = ApprovalDecisionRequest(
        decision=ApprovalDecisionEnum.APPROVE,
        draft_fingerprint="f" * 64,
        edited_payload=None,
        decision_reason="Approved.",
    )

    with pytest.raises(
        RuntimeError,
        match="Database unavailable.",
    ):
        await process_approval(
            approval_id="approval-123",
            request=request,
            current_user=current_user,
            service=service,
        )

    service.process.assert_awaited_once()
