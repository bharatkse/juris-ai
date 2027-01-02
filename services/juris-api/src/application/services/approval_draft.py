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
from typing import TYPE_CHECKING, Any, Protocol

from agentic.tools.messaging.draft import invalid_fields, server_of
from application.authorization.approval_lifecycle.fingerprint import create_draft_fingerprint
from application.authorization.approval_lifecycle.verifier import approved_parameters
from application.services.approval_state import ApprovalTimeLimits, approval_state
from core.dto.approval import ApprovalDraftDTO, SendRouteDTO
from core.dto.clients.connection import ConnectionDTO, ConnectionStatusDTO
from core.dto.clients.mcp import ApprovedSender
from core.enums import ApprovalStatusEnum, SendOutcomeEnum
from core.exceptions.approval import (
    ApprovalConnectionRequiredError,
    ApprovalConversationDeletedError,
    ApprovalDraftChangedError,
    ApprovalDraftInvalidError,
    ApprovalExpiredError,
    ApprovalForbiddenError,
    ApprovalNotActionableError,
    ApprovalNotFoundError,
)
from core.exceptions.mcp import ConnectionsUnavailableError

if TYPE_CHECKING:
    from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
    from adapters.persistence.sqlalchemy.models.approval import Approval
    from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository

# Where a message goes, by our name of its server. None: sending isn't set up.
SendRoutes = Callable[[str], SendRouteDTO | None]

_COPIES = ("cc", "bcc")
# Integrations that take no copies yet (services/mcp-gateway).
_WITHOUT_COPIES = frozenset({"gmail"})


class SendAccounts(Protocol):
    """The users' own accounts, kept by the MCP gateway."""

    async def status(self, integration: str, *, user_id: str) -> ConnectionStatusDTO:
        """ConnectionsUnavailableError if it can't be asked."""
        ...


class ApprovalDraftService:
    """``accounts`` is None while no route needs a user's own account."""

    def __init__(
        self,
        *,
        repository: ApprovalRepository,
        routes: SendRoutes,
        accounts: SendAccounts | None = None,
    ) -> None:
        self._repository = repository
        self._routes = routes
        self._accounts = accounts

    async def connection_of(self, *, approval_id: str, user_id: str) -> ConnectionDTO | None:
        """
        The user's connected account this message goes out from, None without
        one or where none is needed. Asked before the caller locks anything.
        """

        if self._accounts is None:
            return None
        found = await self._repository.get_with_action(approval_id)
        server = server_of(found[1].tool_name or "") if found is not None else None
        route = self._routes(server) if server is not None else None
        if route is None or route.needs_connection is False:
            return None
        if route.integration is None:
            return _UNKNOWN
        try:
            return (await self._accounts.status(route.integration, user_id=user_id)).connection
        except ConnectionsUnavailableError:
            # Raised for a message that needs it (_draft()).
            return _UNKNOWN

    async def for_user(self, *, approval_id: str, user_id: str) -> ApprovalDraftDTO:
        """
        The draft of an approval that waits for a decision, or whose message
        can still be sent. Only for the user who asked for it.
        """

        connection = await self.connection_of(approval_id=approval_id, user_id=user_id)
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
        return self._draft(approval, action, connection)

    async def check(
        self,
        *,
        approval_id: str,
        fingerprint: str | None,
        connection: ConnectionDTO | None,
        edited_payload: Mapping[str, Any] | None = None,
    ) -> ApprovedSender | None:
        """
        The account the message will be sent from, if it is the user's own.

        Raises ApprovalConnectionRequiredError without the account it needs,
        ApprovalDraftChangedError unless the fingerprint is that of the
        draft as it is now, and ApprovalDraftInvalidError if what would be sent,
        with the edit applied, breaks the tool's rules. The caller has locked
        the conversation and records the decision in the same transaction.
        """

        found = await self._repository.get_with_action(approval_id)
        if found is None:
            raise ApprovalNotFoundError("Approval request was not found.")
        draft = self._draft(*found, connection)
        sender = None
        if draft.route is not None and draft.route.needs_connection:
            sender = connection.sender if connection is not None else None
            if sender is None:
                raise ApprovalConnectionRequiredError(
                    "Connect the account this message goes out from to approve it."
                )
        if not hmac.compare_digest((fingerprint or "").encode(), draft.fingerprint.encode()):
            raise ApprovalDraftChangedError(
                "This is not the message that was shown. Load it again."
            )

        fields = approved_parameters(proposed=draft.fields, edited_payload=edited_payload)
        if invalid := _invalid(draft.tool_name, fields, draft.route):
            raise ApprovalDraftInvalidError(
                "The message can't be sent like this.",
                details={"fields": {name: ["Invalid value."] for name in invalid}},
            )
        return sender

    def _draft(
        self, approval: Approval, action: AgentAction, connection: ConnectionDTO | None
    ) -> ApprovalDraftDTO:
        tool_name = action.tool_name or ""
        server = server_of(tool_name)
        if server is None:
            raise ApprovalNotFoundError("This approval has no message.")
        route = self._routes(server)
        if route is None or route.needs_connection is False:
            connection = None
        elif route.needs_connection is None or connection is _UNKNOWN:
            raise ConnectionsUnavailableError
        elif connection is not None and not connection.active:
            connection = None
        fields = approved_parameters(
            proposed=action.parameters, edited_payload=approval.edited_payload
        )
        return ApprovalDraftDTO(
            approval_id=approval.id,
            tool_name=tool_name,
            route=route,
            fields=fields,
            invalid_fields=_invalid(tool_name, fields, route),
            sender=connection.address if connection is not None else None,
            fingerprint=create_draft_fingerprint(
                approval_id=approval.id,
                action_id=action.id,
                tool_name=tool_name,
                server=route.server if route is not None else None,
                fields=fields,
                account=(
                    {"connection": connection.id, "address": connection.address or ""}
                    if connection is not None
                    else None
                ),
            ),
        )


# Stands for a connection the gateway could not be asked about.
_UNKNOWN = ConnectionDTO(id="", active=False, connected_at=datetime.min.replace(tzinfo=UTC))


def _invalid(
    tool_name: str, fields: Mapping[str, Any], route: SendRouteDTO | None
) -> tuple[str, ...]:
    """With what the route can't carry."""

    invalid = set(invalid_fields(tool_name, fields))
    if route is not None and route.integration in _WITHOUT_COPIES:
        invalid |= {name for name in _COPIES if fields.get(name)}
    return tuple(sorted(invalid))


def _can_still_be_sent(approval: Approval, action: AgentAction) -> bool:
    state = approval_state(
        status=approval.status,
        decision_type=approval.decision_type,
        decided_at=approval.decided_at,
        action=action,
        limits=ApprovalTimeLimits.at(datetime.now(UTC)),
    )
    return state.send_outcome is SendOutcomeEnum.NEEDS_CONFIRMATION or (
        state.send_outcome is SendOutcomeEnum.NOT_SENT and state.can_retry
    )
