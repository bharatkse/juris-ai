"""
The message an approval is for, as it would be sent, and its fingerprint.

What the user approves is what they were shown: the fingerprint covers the
fields, the tool, the server and the sending account, and a decision must carry
it. It is worked out each time, never stored and never logged.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agentic.tools.messaging.draft import invalid_fields, server_of
from application.authorization.approval_lifecycle.fingerprint import create_draft_fingerprint
from application.authorization.approval_lifecycle.verifier import approved_parameters
from application.services.approval_state import ApprovalTimeLimits, approval_state
from core.dto.approval import ApprovalDraftDTO, SendRouteDTO
from core.enums import ApprovalStatusEnum, SendOutcomeEnum
from core.exceptions.approval import (
    ApprovalConversationDeletedError,
    ApprovalDraftChangedError,
    ApprovalDraftInvalidError,
    ApprovalExpiredError,
    ApprovalForbiddenError,
    ApprovalNotActionableError,
    ApprovalNotFoundError,
)

if TYPE_CHECKING:
    from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
    from adapters.persistence.sqlalchemy.models.approval import Approval
    from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository

# Where a message goes, by our name of its server. None: sending isn't set up.
SendRoutes = Callable[[str], SendRouteDTO | None]


class ApprovalDraftService:
    def __init__(self, *, repository: ApprovalRepository, routes: SendRoutes) -> None:
        self._repository = repository
        self._routes = routes

    async def for_user(self, *, approval_id: str, user_id: str) -> ApprovalDraftDTO:
        """
        The draft of an approval that waits for a decision, or whose message
        can still be sent. Only for the user who asked for it.
        """

        found = await self._repository.get_with_action(approval_id)
        if found is None:
            raise ApprovalNotFoundError("Approval request was not found.")
        approval, action = found
        if approval.requested_by != user_id:
            raise ApprovalForbiddenError("Not permitted to act on this approval request.")
        if not await self._repository.lock_active_conversation(approval_id):
            raise ApprovalConversationDeletedError(
                "This conversation was deleted, so its approvals can't be read."
            )

        if approval.status is ApprovalStatusEnum.WAITING:
            if approval.is_expired:
                raise ApprovalExpiredError("Approval has expired.")
        elif not _can_still_be_sent(approval, action):
            raise ApprovalNotActionableError(
                f"Approval is not actionable: {approval.status.value}.",
                details={"current_status": approval.status.value},
            )
        return self._draft(approval, action)

    async def check(
        self,
        *,
        approval_id: str,
        fingerprint: str | None,
        edited_payload: Mapping[str, Any] | None = None,
    ) -> None:
        """
        Raises ApprovalDraftChangedError unless the fingerprint is that of the
        draft as it is now, and ApprovalDraftInvalidError if what would be sent,
        with the edit applied, breaks the tool's rules. The caller has locked
        the conversation and records the decision in the same transaction.
        """

        found = await self._repository.get_with_action(approval_id)
        if found is None:
            raise ApprovalNotFoundError("Approval request was not found.")
        draft = self._draft(*found)
        if not hmac.compare_digest((fingerprint or "").encode(), draft.fingerprint.encode()):
            raise ApprovalDraftChangedError(
                "This is not the message that was shown. Load it again."
            )

        fields = approved_parameters(proposed=draft.fields, edited_payload=edited_payload)
        if invalid := invalid_fields(draft.tool_name, fields):
            raise ApprovalDraftInvalidError(
                "The message can't be sent like this.",
                details={"fields": {name: ["Invalid value."] for name in invalid}},
            )

    def _draft(self, approval: Approval, action: AgentAction) -> ApprovalDraftDTO:
        tool_name = action.tool_name or ""
        server = server_of(tool_name)
        if server is None:
            raise ApprovalNotFoundError("This approval has no message.")
        route = self._routes(server)
        fields = approved_parameters(
            proposed=action.parameters, edited_payload=approval.edited_payload
        )
        return ApprovalDraftDTO(
            approval_id=approval.id,
            tool_name=tool_name,
            route=route,
            fields=fields,
            invalid_fields=invalid_fields(tool_name, fields),
            fingerprint=create_draft_fingerprint(
                approval_id=approval.id,
                action_id=action.id,
                tool_name=tool_name,
                server=route.server if route is not None else None,
                fields=fields,
            ),
        )


def _can_still_be_sent(approval: Approval, action: AgentAction) -> bool:
    state = approval_state(
        status=approval.status,
        decision_type=approval.decision_type,
        decided_at=approval.decided_at,
        action=action,
        limits=ApprovalTimeLimits.at(datetime.now(UTC)),
    )
    return state.send_outcome is SendOutcomeEnum.NOT_SENT and state.can_retry
