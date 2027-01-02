"""
Unit tests for approval lifecycle application service.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from application.services.approval_draft import ApprovalDraftService
from application.services.approval_lifecycle import ApprovalLifecycleService
from core.dto.agent_action import AgentActionResponseDTO
from core.dto.approval import ApprovalDecisionRequestDTO
from core.enums import ApprovalDecisionEnum, ApprovalStatusEnum
from core.exceptions.approval import (
    ApprovalDraftChangedError,
    ApprovalError,
    ApprovalExpiredError,
    ApprovalForbiddenError,
    ApprovalNotActionableError,
    ApprovalNotFoundError,
    ApprovalValidationError,
)


def build_action() -> MagicMock:
    """
    Build a mocked AgentActionResponseDTO.
    """

    action = MagicMock(
        spec=AgentActionResponseDTO,
    )

    action.action_id = "action-123"

    return action


OWNER_ID = "approver-123"
OTHER_USER_ID = "user-other-456"


def build_approval_entity(
    *,
    status: ApprovalStatusEnum = ApprovalStatusEnum.WAITING,
    expired: bool = False,
    requested_by: str = OWNER_ID,
) -> MagicMock:
    """
    Build a mocked Approval entity.

    ``requested_by`` defaults to the user the decision tests act as:
    only the requester may decide an approval.
    """

    entity = MagicMock(
        spec=Approval,
    )

    entity.id = "approval-123"
    entity.agent_action_id = "action-123"
    entity.requested_by = requested_by
    entity.status = status
    entity.is_expired = expired
    entity.approved_by = None
    entity.decision_type = None
    entity.decision_reason = None
    entity.edited_payload = None
    entity.decided_at = None

    return entity


@pytest.fixture
def repository() -> MagicMock:
    """
    Provide a mocked approval repository.
    """

    repository = MagicMock(
        spec=ApprovalRepository,
    )

    repository.create = AsyncMock()
    repository.get = AsyncMock()
    repository.save = AsyncMock()
    repository.save_decision = AsyncMock(return_value=True)
    repository.lock_active_conversation = AsyncMock(return_value=True)

    return repository


@pytest.fixture
def session() -> MagicMock:
    """
    Provide a mocked database session.
    """

    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def compliance_log_service() -> MagicMock:
    """
    Provide a mocked ComplianceLogService.
    """

    service = MagicMock()
    service.record_hitl_approval_decision = AsyncMock()

    return service


@pytest.fixture
def drafts() -> MagicMock:
    """
    ApprovalDraftService, which accepts every fingerprint here; its own tests
    are in test_approval_draft.py.
    """

    drafts = MagicMock(spec=ApprovalDraftService)
    drafts.check = AsyncMock()
    return drafts


@pytest.fixture
def service(
    session: MagicMock,
    repository: MagicMock,
    compliance_log_service: MagicMock,
    drafts: MagicMock,
) -> ApprovalLifecycleService:
    """
    Create an ApprovalLifecycleService with mocked dependencies.
    """

    return ApprovalLifecycleService(
        session=session,
        repository=repository,
        compliance_log_service=compliance_log_service,
        drafts=drafts,
    )


# ---------------------------------------------------------------------------
# __init__
# ---------------------------------------------------------------------------


def test_init_rejects_non_positive_ttl(
    session: MagicMock,
    repository: MagicMock,
    compliance_log_service: MagicMock,
) -> None:
    """
    It should reject a non-positive approval TTL.
    """

    with pytest.raises(
        ValueError,
        match="Approval TTL must be greater than zero.",
    ):
        ApprovalLifecycleService(
            session=session,
            repository=repository,
            compliance_log_service=compliance_log_service,
            drafts=MagicMock(),
            approval_ttl_seconds=0,
        )


@pytest.mark.parametrize(
    "ttl",
    [-1, -100],
)
def test_init_rejects_negative_ttl(
    session: MagicMock,
    repository: MagicMock,
    compliance_log_service: MagicMock,
    ttl: int,
) -> None:
    """
    It should reject negative approval TTL values.
    """

    with pytest.raises(
        ValueError,
        match="Approval TTL must be greater than zero.",
    ):
        ApprovalLifecycleService(
            session=session,
            repository=repository,
            compliance_log_service=compliance_log_service,
            drafts=MagicMock(),
            approval_ttl_seconds=ttl,
        )


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@patch(
    "application.services.approval_lifecycle.Approval.from_dto",
)
async def test_create_creates_and_persists_approval(
    mock_from_dto: MagicMock,
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should construct and persist a waiting approval.
    """

    action = build_action()
    entity = build_approval_entity()

    response = MagicMock()

    entity.to_dto.return_value = response
    repository.create.return_value = entity
    mock_from_dto.return_value = entity

    before = datetime.now(UTC)

    result = await service.create(
        action=action,
        requested_by="user-123",
    )

    after = datetime.now(UTC)

    assert result is response

    mock_from_dto.assert_called_once()

    request = mock_from_dto.call_args.kwargs["approval"]

    assert request.agent_action_id == action.action_id
    assert request.requested_by == "user-123"
    assert before + timedelta(seconds=900) <= request.expires_at <= (after + timedelta(seconds=900))

    repository.create.assert_awaited_once_with(
        entity=entity,
    )


@pytest.mark.asyncio
@patch(
    "application.services.approval_lifecycle.Approval.from_dto",
)
async def test_create_uses_configured_ttl(
    mock_from_dto: MagicMock,
    session: MagicMock,
    repository: MagicMock,
    compliance_log_service: MagicMock,
) -> None:
    """
    It should calculate expiration using the configured TTL.
    """

    service = ApprovalLifecycleService(
        session=session,
        repository=repository,
        compliance_log_service=compliance_log_service,
        drafts=MagicMock(),
        approval_ttl_seconds=60,
    )

    action = build_action()
    entity = build_approval_entity()

    mock_from_dto.return_value = entity
    repository.create.return_value = entity

    before = datetime.now(UTC)

    await service.create(
        action=action,
        requested_by="user-123",
    )

    after = datetime.now(UTC)

    request = mock_from_dto.call_args.kwargs["approval"]

    assert before + timedelta(seconds=60) <= request.expires_at <= (after + timedelta(seconds=60))


@pytest.mark.asyncio
@patch(
    "application.services.approval_lifecycle.Approval.from_dto",
)
async def test_create_propagates_approval_error(
    mock_from_dto: MagicMock,
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should propagate ApprovalError unchanged.
    """

    action = build_action()

    error = ApprovalError(
        "approval creation failed",
    )

    mock_from_dto.side_effect = error

    with pytest.raises(
        ApprovalError,
        match="approval creation failed",
    ):
        await service.create(
            action=action,
            requested_by="user-123",
        )

    repository.create.assert_not_awaited()


@pytest.mark.asyncio
@patch(
    "application.services.approval_lifecycle.Approval.from_dto",
)
async def test_create_wraps_unexpected_error(
    mock_from_dto: MagicMock,
    service: ApprovalLifecycleService,
) -> None:
    """
    It should wrap unexpected creation errors.
    """

    action = build_action()

    error = RuntimeError(
        "database failure",
    )

    mock_from_dto.side_effect = error

    with pytest.raises(
        ApprovalError,
        match="Failed to create approval request.",
    ) as exc_info:
        await service.create(
            action=action,
            requested_by="user-123",
        )

    assert exc_info.value.__cause__ is error


# ---------------------------------------------------------------------------
# get
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_returns_approval_dto(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should retrieve an approval and convert it to a DTO.
    """

    entity = build_approval_entity()
    response = MagicMock()

    entity.to_dto.return_value = response
    repository.get.return_value = entity

    result = await service.get(
        "approval-123",
    )

    assert result is response

    repository.get.assert_awaited_once_with(
        "approval-123",
    )

    entity.to_dto.assert_called_once_with()


@pytest.mark.asyncio
async def test_get_raises_not_found_when_repository_returns_none(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should raise ApprovalNotFoundError when approval does not exist.
    """

    repository.get.return_value = None

    with pytest.raises(
        ApprovalNotFoundError,
        match="Approval request was not found.",
    ):
        await service.get(
            "missing-approval",
        )


@pytest.mark.asyncio
async def test_get_wraps_unexpected_repository_error(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should wrap unexpected repository errors.
    """

    error = RuntimeError(
        "database unavailable",
    )

    repository.get.side_effect = error

    with pytest.raises(
        ApprovalError,
        match="Failed to retrieve approval request.",
    ) as exc_info:
        await service.get(
            "approval-123",
        )

    assert exc_info.value.__cause__ is error


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_validate_returns_approved_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should return an approved, non-expired approval.
    """

    entity = build_approval_entity(
        status=ApprovalStatusEnum.APPROVED,
    )

    response = MagicMock()

    entity.to_dto.return_value = response
    repository.get.return_value = entity

    result = await service.validate(
        "approval-123",
    )

    assert result is response

    repository.get.assert_awaited_once_with(
        "approval-123",
    )

    entity.to_dto.assert_called_once_with()

    repository.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_validate_raises_for_non_approved_status(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should reject approvals that are not approved.
    """

    entity = build_approval_entity(
        status=ApprovalStatusEnum.WAITING,
    )

    repository.get.return_value = entity

    with pytest.raises(
        ApprovalValidationError,
        match="Approval is not valid for execution",
    ):
        await service.validate(
            "approval-123",
        )

    repository.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_validate_expires_expired_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should persist an expired state before raising.
    """

    entity = build_approval_entity(
        status=ApprovalStatusEnum.APPROVED,
        expired=True,
    )

    repository.get.return_value = entity
    repository.save.return_value = entity

    with pytest.raises(
        ApprovalExpiredError,
        match="Approval has expired.",
    ):
        await service.validate(
            "approval-123",
        )

    assert entity.status is ApprovalStatusEnum.EXPIRED

    repository.save.assert_awaited_once_with(
        entity=entity,
    )


@pytest.mark.asyncio
async def test_validate_raises_not_found(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should propagate ApprovalNotFoundError.
    """

    repository.get.return_value = None

    with pytest.raises(
        ApprovalNotFoundError,
    ):
        await service.validate(
            "approval-123",
        )


# ---------------------------------------------------------------------------
# process
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_process_routes_approve_decision(
    service: ApprovalLifecycleService,
) -> None:
    """
    It should route APPROVE decisions to approve().
    """

    expected = MagicMock()

    service.approve = AsyncMock(
        return_value=expected,
    )

    request = ApprovalDecisionRequestDTO(
        decision=ApprovalDecisionEnum.APPROVE,
        decision_reason="Looks good.",
    )

    result = await service.process(
        approval_id="approval-123",
        request=request,
        user_id=OWNER_ID,
    )

    assert result is expected

    service.approve.assert_awaited_once_with(
        approval_id="approval-123",
        user_id=OWNER_ID,
        draft_fingerprint=None,
        decision_reason="Looks good.",
    )


@pytest.mark.asyncio
async def test_process_routes_reject_decision(
    service: ApprovalLifecycleService,
) -> None:
    """
    It should route REJECT decisions to reject().
    """

    expected = MagicMock()

    service.reject = AsyncMock(
        return_value=expected,
    )

    request = ApprovalDecisionRequestDTO(
        decision=ApprovalDecisionEnum.REJECT,
        decision_reason="Not permitted.",
    )

    result = await service.process(
        approval_id="approval-123",
        request=request,
        user_id=OWNER_ID,
    )

    assert result is expected

    service.reject.assert_awaited_once_with(
        approval_id="approval-123",
        user_id=OWNER_ID,
        decision_reason="Not permitted.",
    )


@pytest.mark.asyncio
async def test_process_routes_edit_decision(
    service: ApprovalLifecycleService,
) -> None:
    """
    It should route EDIT decisions to edit().
    """

    expected = MagicMock()

    service.edit = AsyncMock(
        return_value=expected,
    )

    payload = {
        "recipient": "new@example.com",
    }

    request = ApprovalDecisionRequestDTO(
        decision=ApprovalDecisionEnum.EDIT,
        edited_payload=payload,
        decision_reason="Change recipient.",
    )

    result = await service.process(
        approval_id="approval-123",
        request=request,
        user_id=OWNER_ID,
    )

    assert result is expected

    service.edit.assert_awaited_once_with(
        approval_id="approval-123",
        user_id=OWNER_ID,
        draft_fingerprint=None,
        edited_payload=payload,
        decision_reason="Change recipient.",
    )


# ---------------------------------------------------------------------------
# approve
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approve_updates_waiting_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should approve a waiting approval.
    """

    entity = build_approval_entity()
    repository.get.return_value = entity
    repository.save.return_value = entity

    response = MagicMock()
    entity.to_dto.return_value = response

    before = datetime.now(UTC)

    result = await service.approve(
        approval_id="approval-123",
        user_id=OWNER_ID,
        decision_reason="Approved by reviewer.",
    )

    after = datetime.now(UTC)

    assert result is response
    assert entity.status is ApprovalStatusEnum.APPROVED
    assert entity.approved_by == "approver-123"
    assert entity.decision_type is ApprovalDecisionEnum.APPROVE
    assert entity.decision_reason == "Approved by reviewer."
    assert before <= entity.decided_at <= after

    repository.save_decision.assert_awaited_once_with(
        entity=entity,
    )


@pytest.mark.asyncio
async def test_approve_records_hitl_compliance_log_entry(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    compliance_log_service: MagicMock,
) -> None:
    """
    Approving a waiting approval must record a HITL_APPROVAL_DECISION
    compliance log entry -- the audit trail's "what a human approved"
    half (application/services/compliance_log.py).
    """

    entity = build_approval_entity()
    repository.get.return_value = entity
    repository.save.return_value = entity
    entity.to_dto.return_value = MagicMock()

    await service.approve(
        approval_id="approval-123",
        user_id=OWNER_ID,
        decision_reason="Approved by reviewer.",
    )

    compliance_log_service.record_hitl_approval_decision.assert_awaited_once_with(
        user_id=OWNER_ID,
        tenant_id="approver-123",
        agent_action_id=entity.agent_action_id,
        approval_id=entity.id,
        decision_type=ApprovalDecisionEnum.APPROVE.value,
    )


@pytest.mark.asyncio
async def test_approve_rejects_non_waiting_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should not approve an already processed approval.
    """

    entity = build_approval_entity(
        status=ApprovalStatusEnum.REJECTED,
    )

    repository.get.return_value = entity

    with pytest.raises(
        ApprovalNotActionableError,
        match="Approval is not actionable",
    ) as exc_info:
        await service.approve(
            approval_id="approval-123",
            user_id=OWNER_ID,
        )

    assert exc_info.value.details == {"current_status": ApprovalStatusEnum.REJECTED.value}
    repository.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_approve_rejects_expired_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should expire an expired waiting approval and reject approval.
    """

    entity = build_approval_entity(
        expired=True,
    )

    repository.get.return_value = entity
    repository.save.return_value = entity

    with pytest.raises(
        ApprovalExpiredError,
        match="Approval has expired.",
    ):
        await service.approve(
            approval_id="approval-123",
            user_id=OWNER_ID,
        )

    assert entity.status is ApprovalStatusEnum.EXPIRED

    repository.save.assert_awaited_once_with(
        entity=entity,
    )


# ---------------------------------------------------------------------------
# reject
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reject_updates_waiting_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should reject a waiting approval.
    """

    entity = build_approval_entity()

    repository.get.return_value = entity
    repository.save.return_value = entity

    response = MagicMock()
    entity.to_dto.return_value = response

    before = datetime.now(UTC)

    result = await service.reject(
        approval_id="approval-123",
        user_id=OWNER_ID,
        decision_reason="Action is not permitted.",
    )

    after = datetime.now(UTC)

    assert result is response
    assert entity.status is ApprovalStatusEnum.REJECTED
    assert entity.approved_by == OWNER_ID
    assert entity.decision_type is ApprovalDecisionEnum.REJECT
    assert entity.decision_reason == "Action is not permitted."
    assert before <= entity.decided_at <= after

    repository.save_decision.assert_awaited_once_with(
        entity=entity,
    )


@pytest.mark.asyncio
async def test_reject_propagates_not_actionable_error(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should not reject an already processed approval.
    """

    entity = build_approval_entity(
        status=ApprovalStatusEnum.APPROVED,
    )

    repository.get.return_value = entity

    with pytest.raises(
        ApprovalNotActionableError,
    ):
        await service.reject(
            approval_id="approval-123",
            user_id=OWNER_ID,
        )

    repository.save.assert_not_awaited()


# ---------------------------------------------------------------------------
# edit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_edit_updates_waiting_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should mark a waiting approval as edited.
    """

    entity = build_approval_entity()

    repository.get.return_value = entity
    repository.save.return_value = entity

    response = MagicMock()
    entity.to_dto.return_value = response

    payload = {
        "recipient": "changed@example.com",
        "subject": "Updated subject",
    }

    before = datetime.now(UTC)

    result = await service.edit(
        approval_id="approval-123",
        user_id=OWNER_ID,
        edited_payload=payload,
        decision_reason="Changed the request.",
    )

    after = datetime.now(UTC)

    assert result is response
    assert entity.status is ApprovalStatusEnum.EDITED
    assert entity.approved_by == OWNER_ID
    assert entity.decision_type is ApprovalDecisionEnum.EDIT
    assert entity.decision_reason == "Changed the request."
    assert entity.edited_payload == payload
    assert before <= entity.decided_at <= after

    repository.save_decision.assert_awaited_once_with(
        entity=entity,
    )


@pytest.mark.asyncio
async def test_edit_allows_none_payload(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should allow an edit without an edited payload.
    """

    entity = build_approval_entity()

    repository.get.return_value = entity
    repository.save.return_value = entity

    await service.edit(
        approval_id="approval-123",
        user_id=OWNER_ID,
        edited_payload=None,
    )

    assert entity.status is ApprovalStatusEnum.EDITED
    assert entity.edited_payload is None
    assert entity.decision_type is ApprovalDecisionEnum.EDIT


@pytest.mark.asyncio
async def test_edit_rejects_non_waiting_approval(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should not edit an already processed approval.
    """

    entity = build_approval_entity(
        status=ApprovalStatusEnum.APPROVED,
    )

    repository.get.return_value = entity

    with pytest.raises(
        ApprovalNotActionableError,
    ):
        await service.edit(
            approval_id="approval-123",
            user_id=OWNER_ID,
            edited_payload={
                "changed": True,
            },
        )

    repository.save.assert_not_awaited()


# ---------------------------------------------------------------------------
# persistence error handling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approve_wraps_unexpected_save_error(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should wrap unexpected approval persistence errors.
    """

    entity = build_approval_entity()

    repository.get.return_value = entity

    error = RuntimeError(
        "database unavailable",
    )

    repository.save_decision.side_effect = error

    with pytest.raises(
        ApprovalError,
        match="Failed to persist approval decision.",
    ) as exc_info:
        await service.approve(
            approval_id="approval-123",
            user_id=OWNER_ID,
        )

    assert exc_info.value.__cause__ is error


@pytest.mark.asyncio
async def test_reject_wraps_unexpected_save_error(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should wrap unexpected rejection persistence errors.
    """

    entity = build_approval_entity()

    repository.get.return_value = entity

    error = RuntimeError(
        "database unavailable",
    )

    repository.save_decision.side_effect = error

    with pytest.raises(
        ApprovalError,
        match="Failed to persist approval decision.",
    ) as exc_info:
        await service.reject(
            approval_id="approval-123",
            user_id=OWNER_ID,
        )

    assert exc_info.value.__cause__ is error


@pytest.mark.asyncio
async def test_edit_wraps_unexpected_save_error(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    It should wrap unexpected edit persistence errors.
    """

    entity = build_approval_entity()

    repository.get.return_value = entity

    error = RuntimeError(
        "database unavailable",
    )

    repository.save_decision.side_effect = error

    with pytest.raises(
        ApprovalError,
        match="Failed to persist approval decision.",
    ) as exc_info:
        await service.edit(
            approval_id="approval-123",
            user_id=OWNER_ID,
            edited_payload={
                "changed": True,
            },
        )

    assert exc_info.value.__cause__ is error


# ---------------------------------------------------------------------------
# ownership: only the requester may act on an approval
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["approve", "reject", "edit"])
async def test_decision_by_non_owner_is_forbidden_and_changes_nothing(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    compliance_log_service: MagicMock,
    method: str,
) -> None:
    """
    Another authenticated user must not be able to decide someone else's
    approval: the call raises and the approval is left untouched.
    """

    entity = build_approval_entity(requested_by=OWNER_ID)
    repository.get.return_value = entity

    kwargs = {"approval_id": "approval-123", "user_id": OTHER_USER_ID}
    if method == "edit":
        kwargs["edited_payload"] = {"to": "attacker@example.com"}

    with pytest.raises(ApprovalForbiddenError):
        await getattr(service, method)(**kwargs)

    assert entity.status is ApprovalStatusEnum.WAITING
    assert entity.approved_by is None
    assert entity.edited_payload is None
    repository.save.assert_not_awaited()
    compliance_log_service.record_hitl_approval_decision.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "decision",
    [ApprovalDecisionEnum.APPROVE, ApprovalDecisionEnum.REJECT, ApprovalDecisionEnum.EDIT],
)
async def test_process_by_non_owner_is_forbidden(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    decision: ApprovalDecisionEnum,
) -> None:
    """
    process() is the endpoint's entry point; it must enforce ownership for
    every decision type.
    """

    repository.get.return_value = build_approval_entity(requested_by=OWNER_ID)

    with pytest.raises(ApprovalForbiddenError):
        await service.process(
            approval_id="approval-123",
            request=ApprovalDecisionRequestDTO(
                decision=decision,
                edited_payload={"x": 1} if decision is ApprovalDecisionEnum.EDIT else None,
            ),
            user_id=OTHER_USER_ID,
        )

    repository.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_non_owner_cannot_trigger_expiry_or_learn_state(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    """
    Ownership is checked before expiry/status: a non-owner gets
    ApprovalForbiddenError (not ApprovalExpiredError) and the expired
    approval is not written.
    """

    repository.get.return_value = build_approval_entity(requested_by=OWNER_ID, expired=True)

    with pytest.raises(ApprovalForbiddenError):
        await service.approve(approval_id="approval-123", user_id=OTHER_USER_ID)

    repository.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_non_owner_gets_forbidden_not_not_actionable(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    repository.get.return_value = build_approval_entity(
        requested_by=OWNER_ID, status=ApprovalStatusEnum.APPROVED
    )

    with pytest.raises(ApprovalForbiddenError):
        await service.reject(approval_id="approval-123", user_id=OTHER_USER_ID)


@pytest.mark.asyncio
async def test_get_and_validate_enforce_ownership_when_user_given(
    service: ApprovalLifecycleService,
    repository: MagicMock,
) -> None:
    entity = build_approval_entity(requested_by=OWNER_ID, status=ApprovalStatusEnum.APPROVED)
    entity.to_dto.return_value = MagicMock()
    repository.get.return_value = entity

    with pytest.raises(ApprovalForbiddenError):
        await service.get("approval-123", user_id=OTHER_USER_ID)
    with pytest.raises(ApprovalForbiddenError):
        await service.validate("approval-123", user_id=OTHER_USER_ID)

    assert await service.get("approval-123", user_id=OWNER_ID) is entity.to_dto.return_value
    assert await service.validate("approval-123", user_id=OWNER_ID) is entity.to_dto.return_value


def test_forbidden_error_maps_to_http_403() -> None:
    error = ApprovalForbiddenError("nope")

    assert error.status_code == 403
    assert error.error_code == "FORBIDDEN"


# ---------------------------------------------------------------------------
# commit boundary: a decision or expiry is committed by the service itself
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["approve", "reject", "edit"])
async def test_decision_is_committed_after_save_and_compliance_record(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    compliance_log_service: MagicMock,
    session: MagicMock,
    method: str,
) -> None:
    """
    The decision and its compliance record are committed together,
    before the method returns, so nothing the caller does afterwards
    (e.g. resuming the execution) can roll them back.
    """

    entity = build_approval_entity(requested_by=OWNER_ID)
    repository.get.return_value = entity
    repository.save.return_value = entity

    calls: list[str] = []
    repository.save_decision.side_effect = lambda *, entity: calls.append("save") or True
    compliance_log_service.record_hitl_approval_decision.side_effect = lambda **_: calls.append(
        "compliance"
    )
    session.commit.side_effect = lambda: calls.append("commit")

    await getattr(service, method)(approval_id="approval-123", user_id=OWNER_ID)

    assert calls == ["save", "compliance", "commit"]


@pytest.mark.asyncio
async def test_decision_is_not_committed_when_compliance_record_fails(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    compliance_log_service: MagicMock,
    session: MagicMock,
) -> None:
    entity = build_approval_entity(requested_by=OWNER_ID)
    repository.get.return_value = entity
    repository.save.return_value = entity
    compliance_log_service.record_hitl_approval_decision.side_effect = RuntimeError("down")

    with pytest.raises(ApprovalError):
        await service.approve(approval_id="approval-123", user_id=OWNER_ID)

    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["approve", "validate"])
async def test_expiry_is_committed_before_expired_error_is_raised(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    session: MagicMock,
    method: str,
) -> None:
    """
    The request-level rollback that follows ApprovalExpiredError must
    not discard the EXPIRED status.
    """

    entity = build_approval_entity(requested_by=OWNER_ID, expired=True)
    repository.get.return_value = entity
    repository.save.return_value = entity

    with pytest.raises(ApprovalExpiredError):
        if method == "approve":
            await service.approve(approval_id="approval-123", user_id=OWNER_ID)
        else:
            await service.validate("approval-123")

    assert entity.status is ApprovalStatusEnum.EXPIRED
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rejected_decision_attempts_are_not_committed(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    session: MagicMock,
) -> None:
    repository.get.return_value = build_approval_entity(
        requested_by=OWNER_ID, status=ApprovalStatusEnum.APPROVED
    )

    with pytest.raises(ApprovalNotActionableError):
        await service.approve(approval_id="approval-123", user_id=OWNER_ID)

    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["approve", "reject", "edit"])
async def test_a_decision_that_loses_the_race_is_refused_and_changes_nothing(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    compliance_log_service: MagicMock,
    session: MagicMock,
    method: str,
) -> None:
    """
    Another decision was recorded between the read and the write: the
    conditional write matches nothing, so this one is refused with the
    approval's current status, and nothing is logged or committed.
    """

    entity = build_approval_entity(requested_by=OWNER_ID)
    repository.get.return_value = entity

    # The reload after a lost write shows the decision that won.
    async def lost(*, entity: MagicMock) -> bool:
        entity.status = ApprovalStatusEnum.REJECTED
        return False

    repository.save_decision.side_effect = lost

    with pytest.raises(ApprovalNotActionableError) as exc_info:
        await getattr(service, method)(approval_id="approval-123", user_id=OWNER_ID)

    assert exc_info.value.status_code == 409
    assert exc_info.value.details == {"current_status": ApprovalStatusEnum.REJECTED.value}
    compliance_log_service.record_hitl_approval_decision.assert_not_awaited()
    session.commit.assert_not_awaited()


# ---------------------------------------------------------------------------
# the message the user was shown (application/services/approval_draft.py)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", [ApprovalDecisionEnum.APPROVE, ApprovalDecisionEnum.EDIT])
async def test_a_send_is_decided_only_for_the_message_that_was_shown(
    service: ApprovalLifecycleService,
    repository: MagicMock,
    drafts: MagicMock,
    session: MagicMock,
    decision: ApprovalDecisionEnum,
) -> None:
    entity = build_approval_entity()
    repository.get.return_value = entity
    drafts.check.side_effect = ApprovalDraftChangedError("another message")
    edit = {"body": "new"} if decision is ApprovalDecisionEnum.EDIT else None

    with pytest.raises(ApprovalDraftChangedError):
        await service.process(
            approval_id="approval-123",
            request=ApprovalDecisionRequestDTO(
                decision=decision, edited_payload=edit, draft_fingerprint="seen"
            ),
            user_id=OWNER_ID,
        )

    checked = drafts.check.await_args.kwargs
    assert checked["approval_id"] == "approval-123"
    assert checked["fingerprint"] == "seen"
    assert checked.get("edited_payload") == edit
    assert entity.status is ApprovalStatusEnum.WAITING
    repository.save_decision.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_rejection_needs_no_fingerprint(
    service: ApprovalLifecycleService, repository: MagicMock, drafts: MagicMock
) -> None:
    repository.get.return_value = build_approval_entity()

    await service.process(
        approval_id="approval-123",
        request=ApprovalDecisionRequestDTO(decision=ApprovalDecisionEnum.REJECT),
        user_id=OWNER_ID,
    )

    drafts.check.assert_not_awaited()
    repository.save_decision.assert_awaited_once()
