"""
Human approval lifecycle application service.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from application.authorization.approval_lifecycle.protocols import (
    ApprovalLifecycleServiceProtocol,
)
from application.services.approval_state import ApprovalTimeLimits, approval_state
from application.services.base import BaseService
from core.dto.agent_action import AgentActionResponseDTO
from core.dto.approval import (
    ApprovalDecisionRequestDTO,
    ApprovalRequestDTO,
    ApprovalResponseDTO,
)
from core.dto.clients.mcp import ApprovedSender
from core.enums import AgentActionStatusEnum, ApprovalDecisionEnum, ApprovalStatusEnum
from core.exceptions.approval import (
    ApprovalConversationDeletedError,
    ApprovalError,
    ApprovalExpiredError,
    ApprovalForbiddenError,
    ApprovalNotActionableError,
    ApprovalNotFoundError,
    ApprovalRenewalNotAllowedError,
    ApprovalValidationError,
)
from core.exceptions.mcp import ConnectionsUnavailableError

if TYPE_CHECKING:
    from application.services.approval_draft import ApprovalDraftService
    from application.services.compliance_log import ComplianceLogService

logger = get_logger(__name__)


def _set_sender(entity: Approval, sender: ApprovedSender | None) -> None:
    entity.connection_id = sender.connection if sender is not None else None
    entity.account_hash = sender.account if sender is not None else None


class ApprovalLifecycleService(BaseService, ApprovalLifecycleServiceProtocol):
    """
    Application service for the complete human approval lifecycle.

    Responsibilities:
    - create approval requests,
    - retrieve approvals,
    - validate approvals,
    - process human decisions,
    - approve waiting requests,
    - reject waiting requests,
    - edit waiting requests,
    - expire invalid approvals.

    It does not:
    - perform RBAC authorization,
    - evaluate approval policy,
    - authenticate users,
    - execute actions,
    - modify AgentActions directly.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        repository: ApprovalRepository,
        compliance_log_service: ComplianceLogService,
        drafts: ApprovalDraftService,
        approval_ttl_seconds: int = 900,
    ) -> None:
        super().__init__(session)
        if approval_ttl_seconds <= 0:
            raise ValueError(
                "Approval TTL must be greater than zero.",
            )

        self._repository = repository
        self._compliance_log_service = compliance_log_service
        self._drafts = drafts
        self._approval_ttl_seconds = approval_ttl_seconds

    async def create(
        self,
        *,
        action: AgentActionResponseDTO,
        requested_by: str,
    ) -> ApprovalResponseDTO:
        """
        Create and persist a waiting approval request.
        """

        try:
            now = datetime.now(UTC)

            request = ApprovalRequestDTO(
                agent_action_id=action.action_id,
                requested_by=requested_by,
                expires_at=now
                + timedelta(
                    seconds=self._approval_ttl_seconds,
                ),
            )

            entity = Approval.from_dto(
                approval=request,
            )

            persisted = await self._repository.create(
                entity=entity,
            )

            logger.info(
                "Approval request created.",
                extra={
                    "approval_id": persisted.id,
                    "agent_action_id": persisted.agent_action_id,
                    "requested_by": requested_by,
                },
            )

            return persisted.to_dto()

        except ApprovalError:
            logger.exception(
                "Approval request creation failed.",
                extra={
                    "action_id": action.action_id,
                    "requested_by": requested_by,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while creating approval request.",
                extra={
                    "action_id": action.action_id,
                    "requested_by": requested_by,
                },
            )

            raise ApprovalError(
                "Failed to create approval request.",
            ) from exc

    async def get(
        self,
        approval_id: str,
        *,
        user_id: str | None = None,
    ) -> ApprovalResponseDTO:
        """
        Retrieve an approval request.

        When ``user_id`` is given, only the requester may retrieve it.
        """

        try:
            entity = await self._get_entity(
                approval_id,
            )

            if user_id is not None:
                self._ensure_owner(entity, user_id)

            return entity.to_dto()

        except (ApprovalNotFoundError, ApprovalForbiddenError):
            logger.warning(
                "Approval request not found or not permitted.",
                extra={
                    "approval_id": approval_id,
                },
            )
            raise

        except ApprovalError:
            logger.exception(
                "Approval request retrieval failed.",
                extra={
                    "approval_id": approval_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while retrieving approval request.",
                extra={
                    "approval_id": approval_id,
                },
            )

            raise ApprovalError(
                "Failed to retrieve approval request.",
            ) from exc

    async def validate(
        self,
        approval_id: str,
        *,
        user_id: str | None = None,
    ) -> ApprovalResponseDTO:
        """
        Validate that an approval is currently executable.

        When ``user_id`` is given, only the requester may validate it.
        """

        try:
            entity = await self._get_entity(
                approval_id,
            )

            if user_id is not None:
                self._ensure_owner(entity, user_id)

            if entity.is_expired:
                await self._expire(
                    entity,
                )

                raise ApprovalExpiredError(
                    "Approval has expired.",
                )

            if entity.status != ApprovalStatusEnum.APPROVED:
                raise ApprovalValidationError(
                    "Approval is not valid for execution: " f"{entity.status.value}.",
                )

            logger.info(
                "Approval validated for execution.",
                extra={
                    "approval_id": entity.id,
                    "agent_action_id": entity.agent_action_id,
                },
            )

            return entity.to_dto()

        except (
            ApprovalNotFoundError,
            ApprovalForbiddenError,
            ApprovalExpiredError,
            ApprovalValidationError,
        ):
            logger.warning(
                "Approval validation failed.",
                extra={
                    "approval_id": approval_id,
                },
            )
            raise

        except ApprovalError:
            logger.exception(
                "Approval validation failed unexpectedly.",
                extra={
                    "approval_id": approval_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while validating approval.",
                extra={
                    "approval_id": approval_id,
                },
            )

            raise ApprovalError(
                "Failed to validate approval request.",
            ) from exc

    async def process(
        self,
        *,
        approval_id: str,
        request: ApprovalDecisionRequestDTO,
        user_id: str,
    ) -> ApprovalResponseDTO:
        """
        Process a human approval decision.

        This is the application-facing entry point for approval
        decisions.
        """

        try:
            if request.decision == ApprovalDecisionEnum.APPROVE:
                return await self.approve(
                    approval_id=approval_id,
                    user_id=user_id,
                    draft_fingerprint=request.draft_fingerprint,
                    decision_reason=request.decision_reason,
                )

            if request.decision == ApprovalDecisionEnum.REJECT:
                return await self.reject(
                    approval_id=approval_id,
                    user_id=user_id,
                    decision_reason=request.decision_reason,
                )

            if request.decision == ApprovalDecisionEnum.EDIT:
                return await self.edit(
                    approval_id=approval_id,
                    user_id=user_id,
                    draft_fingerprint=request.draft_fingerprint,
                    edited_payload=request.edited_payload,
                    decision_reason=request.decision_reason,
                )

            raise ApprovalValidationError(
                f"Unsupported approval decision: {request.decision}.",
            )

        except ConnectionsUnavailableError:
            raise

        except ApprovalError:
            logger.exception(
                "Approval decision processing failed.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                    "decision": request.decision.value,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while processing approval decision.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                    "decision": request.decision.value,
                },
            )

            raise ApprovalError(
                "Failed to process approval decision.",
            ) from exc

    async def approve(
        self,
        *,
        approval_id: str,
        user_id: str,
        draft_fingerprint: str | None = None,
        decision_reason: str | None = None,
    ) -> ApprovalResponseDTO:
        """
        Approve a waiting approval request, for the message with this
        fingerprint (ApprovalDraftService).
        """

        try:
            connection = await self._drafts.connection_of(approval_id=approval_id, user_id=user_id)
            entity = await self._get_waiting_entity(
                approval_id,
                user_id=user_id,
            )
            sender = await self._drafts.check(
                approval_id=approval_id, fingerprint=draft_fingerprint, connection=connection
            )

            _set_sender(entity, sender)
            entity.status = ApprovalStatusEnum.APPROVED
            entity.approved_by = user_id
            entity.decision_type = ApprovalDecisionEnum.APPROVE
            entity.decision_reason = decision_reason
            entity.decided_at = datetime.now(UTC)

            return await self._save_decision(
                entity=entity,
                user_id=user_id,
            )

        except ConnectionsUnavailableError:
            raise

        except ApprovalError:
            logger.exception(
                "Failed to approve approval request.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while approving approval request.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )

            raise ApprovalError(
                "Failed to approve approval request.",
            ) from exc

    async def reject(
        self,
        *,
        approval_id: str,
        user_id: str,
        decision_reason: str | None = None,
    ) -> ApprovalResponseDTO:
        """
        Reject a waiting approval request.
        """

        try:
            entity = await self._get_waiting_entity(
                approval_id,
                user_id=user_id,
            )

            entity.status = ApprovalStatusEnum.REJECTED
            entity.approved_by = user_id
            entity.decision_type = ApprovalDecisionEnum.REJECT
            entity.decision_reason = decision_reason
            entity.decided_at = datetime.now(UTC)

            return await self._save_decision(
                entity=entity,
                user_id=user_id,
            )

        except ApprovalError:
            logger.exception(
                "Failed to reject approval request.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while rejecting approval request.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )

            raise ApprovalError(
                "Failed to reject approval request.",
            ) from exc

    async def edit(
        self,
        *,
        approval_id: str,
        user_id: str,
        draft_fingerprint: str | None = None,
        edited_payload: dict[str, Any] | None = None,
        decision_reason: str | None = None,
    ) -> ApprovalResponseDTO:
        """
        Mark a waiting approval request as edited.

        The current approval cycle becomes invalid.
        A new approval cycle is required for the changed action.

        The edit is checked first: one the tool would refuse decides nothing.
        """

        try:
            connection = await self._drafts.connection_of(approval_id=approval_id, user_id=user_id)
            entity = await self._get_waiting_entity(
                approval_id,
                user_id=user_id,
            )
            sender = await self._drafts.check(
                approval_id=approval_id,
                fingerprint=draft_fingerprint,
                connection=connection,
                edited_payload=edited_payload,
            )

            _set_sender(entity, sender)
            entity.status = ApprovalStatusEnum.EDITED
            entity.approved_by = user_id
            entity.decision_type = ApprovalDecisionEnum.EDIT
            entity.decision_reason = decision_reason
            # On top of the edits a renewed approval starts with (renew()).
            entity.edited_payload = {
                **(entity.edited_payload or {}),
                **(edited_payload or {}),
            } or None
            entity.decided_at = datetime.now(UTC)

            return await self._save_decision(
                entity=entity,
                user_id=user_id,
            )

        except ConnectionsUnavailableError:
            raise

        except ApprovalError:
            logger.exception(
                "Failed to edit approval request.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while editing approval request.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )

            raise ApprovalError(
                "Failed to edit approval request.",
            ) from exc

    async def renew(self, *, approval_id: str, user_id: str) -> ApprovalResponseDTO:
        """
        Ask again about a message that was not sent because its connection
        ended or changed: a new approval of the same message, edits included,
        in place of this one, which is cancelled. Nothing is sent.

        ApprovalRenewalNotAllowedError unless the message is proven unsent for
        that reason.
        """

        entity = await self._get_entity(approval_id)
        self._ensure_owner(entity, user_id)
        if not await self._repository.lock_active_conversation(approval_id):
            raise ApprovalConversationDeletedError(
                "This conversation was deleted, so its approvals can't be decided.",
            )
        found = await self._repository.lock_with_action(approval_id)
        conversation_id = await self._repository.conversation_of(approval_id)
        if found is None or conversation_id is None:
            raise ApprovalNotFoundError("Approval request was not found.")
        old, action = found
        now = datetime.now(UTC)
        if not approval_state(
            status=old.status,
            decision_type=old.decision_type,
            decided_at=old.decided_at,
            action=action,
            limits=ApprovalTimeLimits.at(now),
            connection_id=old.connection_id,
        ).can_renew:
            raise ApprovalRenewalNotAllowedError("There is nothing to review again.")

        old.status = ApprovalStatusEnum.CANCELLED
        action.status = AgentActionStatusEnum.PENDING_APPROVAL
        action.result = None
        new = await self._repository.create(
            entity=Approval(
                agent_action_id=action.id,
                requested_by=user_id,
                status=ApprovalStatusEnum.WAITING,
                expires_at=now + timedelta(seconds=self._approval_ttl_seconds),
                edited_payload=old.edited_payload,
            )
        )
        if not await self._repository.replace_in_message(
            conversation_id=conversation_id,
            old_id=old.id,
            shown={"approval_id": new.id, "expires_at": new.expires_at.isoformat()},
        ):
            # Without its card nobody could decide the new one.
            raise ApprovalRenewalNotAllowedError("There is nothing to review again.")
        await self.commit()
        logger.info(
            "An approval was renewed.",
            extra={"approval_id": new.id, "replaces": old.id, "user_id": user_id},
        )
        return new.to_dto()

    async def _get_entity(
        self,
        approval_id: str,
    ) -> Approval:
        """
        Retrieve an approval entity.
        """

        try:
            entity = await self._repository.get(
                approval_id,
            )

            if entity is None:
                raise ApprovalNotFoundError(
                    "Approval request was not found.",
                )

            return entity

        except ApprovalNotFoundError:
            raise

        except ApprovalError:
            raise

        except Exception as exc:
            logger.exception(
                "Failed to retrieve approval entity.",
                extra={
                    "approval_id": approval_id,
                },
            )

            raise ApprovalError(
                "Failed to retrieve approval request.",
            ) from exc

    @staticmethod
    def _ensure_owner(
        entity: Approval,
        user_id: str,
    ) -> None:
        """
        Only the user who requested an approval may act on it.
        """

        if entity.requested_by != user_id:
            logger.warning(
                "Approval access denied: user is not the requester.",
                extra={
                    "approval_id": entity.id,
                    "user_id": user_id,
                },
            )
            raise ApprovalForbiddenError(
                "Not permitted to act on this approval request.",
            )

    async def _get_waiting_entity(
        self,
        approval_id: str,
        *,
        user_id: str,
    ) -> Approval:
        """
        Retrieve an approval that is still actionable by ``user_id``.

        Ownership is checked before expiry/status so a non-owner learns
        nothing about the approval's state and can't trigger its expiry.
        """

        try:
            entity = await self._get_entity(
                approval_id,
            )

            self._ensure_owner(entity, user_id)

            # Locked until the decision commits (save_decision() checks again).
            if not await self._repository.lock_active_conversation(approval_id):
                raise ApprovalConversationDeletedError(
                    "This conversation was deleted, so its approvals can't be decided.",
                )

            if entity.is_expired:
                await self._expire(
                    entity,
                )

                raise ApprovalExpiredError(
                    "Approval has expired.",
                )

            if entity.status != ApprovalStatusEnum.WAITING:
                raise ApprovalNotActionableError(
                    "Approval is not actionable: " f"{entity.status.value}.",
                    details={"current_status": entity.status.value},
                )

            return entity

        except (
            ApprovalNotFoundError,
            ApprovalForbiddenError,
            ApprovalConversationDeletedError,
            ApprovalExpiredError,
            ApprovalNotActionableError,
        ):
            raise

        except ApprovalError:
            logger.exception(
                "Failed to resolve waiting approval.",
                extra={
                    "approval_id": approval_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while resolving waiting approval.",
                extra={
                    "approval_id": approval_id,
                },
            )

            raise ApprovalError(
                "Failed to resolve approval request.",
            ) from exc

    async def _save_decision(
        self,
        *,
        entity: Approval,
        user_id: str,
    ) -> ApprovalResponseDTO:
        """
        Persist and commit an approval decision and its compliance
        record.

        The decision is written only if the approval is still WAITING in
        the database (a conditional write), so of two concurrent decisions
        only one is recorded. The other raises ApprovalNotActionableError
        (409) with the approval's current status, writing nothing: no
        compliance record, and no resume by the caller.
        """

        approval_id = entity.id

        try:
            if not await self._repository.save_decision(entity=entity):
                # Nothing was written, so nothing to roll back (a rollback
                # would also expire the request's other objects, such as
                # the current user). entity now holds the winning decision.
                current_status = entity.status.value

                logger.info(
                    "Approval decision refused: another decision was recorded first.",
                    extra={
                        "approval_id": approval_id,
                        "user_id": user_id,
                        "current_status": current_status,
                    },
                )
                raise ApprovalNotActionableError(
                    f"Approval is not actionable: {current_status}.",
                    details={"current_status": current_status},
                )

            persisted = entity

            logger.info(
                "Approval decision persisted.",
                extra={
                    "approval_id": persisted.id,
                    "agent_action_id": persisted.agent_action_id,
                    "decision": (
                        persisted.decision_type.value if persisted.decision_type else None
                    ),
                    "user_id": user_id,
                },
            )

            # Compliance log: a thin pointer into this HITL decision --
            # see ComplianceLogService.record_hitl_approval_decision's
            # docstring for why request_id is not supplied here. It
            # shares the decision's transaction, same as ChatService's
            # compliance writes: a failure here fails the decision
            # rather than leaving one without the other.
            await self._compliance_log_service.record_hitl_approval_decision(
                user_id=user_id,
                tenant_id=user_id,
                agent_action_id=persisted.agent_action_id,
                approval_id=persisted.id,
                decision_type=(
                    persisted.decision_type.value if persisted.decision_type else "unknown"
                ),
            )

            # Committed here, before anything acts on the decision, so a
            # later failure (e.g. HitlResumeService) can't roll it back.
            await self.commit()

            return persisted.to_dto()

        except ApprovalError:
            logger.exception(
                "Approval decision persistence failed.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while persisting approval decision.",
                extra={
                    "approval_id": approval_id,
                    "user_id": user_id,
                },
            )

            raise ApprovalError(
                "Failed to persist approval decision.",
            ) from exc

    async def _expire(
        self,
        entity: Approval,
    ) -> ApprovalResponseDTO:
        """
        Persist and commit the expired state.
        """

        try:
            entity.status = ApprovalStatusEnum.EXPIRED

            persisted = await self._repository.save(
                entity=entity,
            )

            # Committed before the caller raises ApprovalExpiredError,
            # whose request-level rollback would otherwise discard it.
            await self.commit()

            logger.info(
                "Approval request expired.",
                extra={
                    "approval_id": persisted.id,
                    "agent_action_id": persisted.agent_action_id,
                },
            )

            return persisted.to_dto()

        except ApprovalError:
            logger.exception(
                "Approval expiration failed.",
                extra={
                    "approval_id": entity.id,
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Unexpected error while expiring approval request.",
                extra={
                    "approval_id": entity.id,
                },
            )

            raise ApprovalError(
                "Failed to expire approval request.",
            ) from exc
