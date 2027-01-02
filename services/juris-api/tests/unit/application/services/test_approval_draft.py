"""The message an approval is for: what is shown, what its fingerprint covers, and who may see it."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from agentic.tools.constants import GATED_TOOLS
from agentic.tools.messaging.draft import invalid_fields, server_of
from application.services.approval_draft import ApprovalDraftService
from core.dto.approval import SendRouteDTO
from core.dto.clients.connection import ConnectionDTO, ConnectionStatusDTO
from core.dto.clients.mcp import ApprovedSender
from core.enums import (
    AgentActionStatusEnum,
    ApprovalDecisionEnum,
    ApprovalStatusEnum,
)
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

OWNER = "user_1"
EMAIL = {"to": "ann@example.org", "subject": "Hello", "body": "First line\nSecond line"}
SANDBOX = SendRouteDTO(server="sandbox-messaging", sandbox=True)


class World:
    """One approval with its action, and where its message would go."""

    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.approval: Any = SimpleNamespace(
            id="appr_1",
            requested_by=OWNER,
            status=ApprovalStatusEnum.WAITING,
            is_expired=False,
            decision_type=None,
            decided_at=None,
            edited_payload=None,
        )
        self.action: Any = SimpleNamespace(
            id="actn_1",
            tool_name="email_send",
            parameters=dict(EMAIL),
            status=AgentActionStatusEnum.PENDING_APPROVAL,
            result=None,
            updated_at=now,
        )
        self.route: SendRouteDTO | None = SANDBOX
        self.repository = MagicMock(spec=ApprovalRepository)
        self.repository.get_with_action = AsyncMock(
            side_effect=lambda _: (self.approval, self.action)
        )
        self.repository.lock_active_conversation = AsyncMock(return_value=True)
        self.service = ApprovalDraftService(
            repository=self.repository, routes=lambda _name: self.route
        )

    async def draft(self) -> Any:
        return await self.service.for_user(approval_id="appr_1", user_id=OWNER)

    async def check(self, fingerprint: str | None, edit: dict[str, Any] | None = None) -> Any:
        return await self.service.check(
            approval_id="appr_1",
            fingerprint=fingerprint,
            connection=await self.service.connection_of(approval_id="appr_1", user_id=OWNER),
            edited_payload=edit,
        )

    def decided(self, *, result: dict[str, Any] | None, **edit: Any) -> None:
        self.approval.status = ApprovalStatusEnum.EDITED if edit else ApprovalStatusEnum.APPROVED
        self.approval.decision_type = (
            ApprovalDecisionEnum.EDIT if edit else ApprovalDecisionEnum.APPROVE
        )
        self.approval.edited_payload = edit or None
        self.approval.decided_at = datetime.now(UTC) - timedelta(minutes=1)
        self.action.status = AgentActionStatusEnum.FAILED
        self.action.result = result


@pytest.fixture
def world() -> World:
    return World()


async def test_the_draft_is_the_stored_message(world: World) -> None:
    world.action.parameters["unheard_of"] = "x"

    draft = await world.draft()

    assert draft.fields == {**EMAIL, "unheard_of": "x"}
    assert draft.tool_name == "email_send"
    assert draft.route == SANDBOX
    # A field the tool doesn't know can't be sent, and is shown all the same.
    assert draft.invalid_fields == ("other",)


@pytest.mark.parametrize("tool", sorted(GATED_TOOLS))
def test_every_gated_tool_has_a_server(tool: str) -> None:
    assert server_of(tool)


def test_invalid_fields_name_fields_and_never_values() -> None:
    assert invalid_fields("email_send", EMAIL) == ()
    assert invalid_fields("email_send", {"to": "no address", "subject": "", "secret word": 1}) == (
        "body",
        "other",
        "subject",
        "to",
    )


def _change(name: str) -> Any:
    def change(world: World) -> None:
        match name:
            case "approval":
                world.approval.id = "appr_2"
            case "action":
                world.action.id = "actn_2"
            case "tool":
                world.action.tool_name = "slack_post"
            case "server":
                world.route = SendRouteDTO(server="gmail", sandbox=True)
            case "no_server":
                world.route = None
            case "field":
                world.action.parameters["body"] += " "
            case "more_fields":
                world.action.parameters["cc"] = ["x@example.org"]

    return change


@pytest.mark.parametrize(
    "what", ["approval", "action", "tool", "server", "no_server", "field", "more_fields"]
)
async def test_the_fingerprint_changes_with_everything_that_is_approved(
    world: World, what: str
) -> None:
    seen = (await world.draft()).fingerprint
    await world.check(seen)

    _change(what)(world)

    with pytest.raises(ApprovalDraftChangedError):
        await world.check(seen)


async def test_the_fingerprint_does_not_depend_on_what_the_gateway_says_now(world: World) -> None:
    seen = (await world.draft()).fingerprint
    world.route = SendRouteDTO(server="sandbox-messaging", sandbox=None)
    assert (await world.draft()).fingerprint == seen


async def test_a_fingerprint_has_this_format(world: World) -> None:
    """Changing it on purpose needs a new _DRAFT_FORMAT: cards that are open stop working."""

    assert (await world.draft()).fingerprint == (
        "7f7c71ad435a14426aed96d1e8757b2367650b819e7d0fcbe3ecc43b424d8940"
    )


@pytest.mark.parametrize("fingerprint", [None, "", "f" * 64, "ü"])
async def test_a_missing_or_wrong_fingerprint_is_refused(
    world: World, fingerprint: str | None
) -> None:
    with pytest.raises(ApprovalDraftChangedError):
        await world.check(fingerprint)


async def test_an_edit_is_checked_with_the_rules_of_the_tool(world: World) -> None:
    seen = (await world.draft()).fingerprint

    await world.check(seen, {"subject": "New"})
    with pytest.raises(ApprovalDraftInvalidError) as refused:
        await world.check(seen, {"to": "nobody", "x": 1})

    assert refused.value.details == {
        "fields": {"other": ["Invalid value."], "to": ["Invalid value."]}
    }
    assert "nobody" not in str(refused.value)


async def test_a_draft_that_breaks_the_rules_cannot_be_approved(world: World) -> None:
    world.action.parameters = {"to": "ann@example.org"}
    seen = await world.draft()

    assert seen.invalid_fields == ("body", "subject")
    with pytest.raises(ApprovalDraftInvalidError):
        await world.check(seen.fingerprint)


# --- Who, and when ------------------------------------------------------------


async def test_only_the_user_who_asked_may_see_it(world: World) -> None:
    with pytest.raises(ApprovalForbiddenError):
        await world.service.for_user(approval_id="appr_1", user_id="user_2")


async def test_unknown_expired_and_deleted(world: World) -> None:
    world.approval.is_expired = True
    with pytest.raises(ApprovalExpiredError):
        await world.draft()

    world.repository.lock_active_conversation.return_value = False
    with pytest.raises(ApprovalConversationDeletedError):
        await world.draft()

    world.repository.get_with_action.side_effect = lambda _: None
    with pytest.raises(ApprovalNotFoundError):
        await world.draft()


async def test_a_message_that_can_still_be_sent_is_shown_with_its_edit(world: World) -> None:
    world.decided(result={"send_outcome": "not_sent"}, subject="Edited")
    assert (await world.draft()).fields == {**EMAIL, "subject": "Edited"}


@pytest.mark.parametrize("outcome", ["sent", "unknown", "refused"])
async def test_a_message_that_is_done_with_is_not_shown(world: World, outcome: str) -> None:
    world.decided(result={"send_outcome": outcome, "tool_result": {"success": True}})
    with pytest.raises(ApprovalNotActionableError):
        await world.draft()


# --- From the user's own Gmail ------------------------------------------------------

CONNECTION = ConnectionDTO(
    id="c1",
    active=True,
    address="me@example.org",
    account="hash",
    connected_at=datetime(2027, 1, 1, tzinfo=UTC),
)


@pytest.fixture
def gmail(world: World) -> AsyncMock:
    """The connection's status, as the gateway says it."""

    status = AsyncMock(
        return_value=ConnectionStatusDTO(integration="gmail", available=True, connection=CONNECTION)
    )
    world.route = SendRouteDTO(
        server="google-gmail", sandbox=False, needs_connection=True, integration="gmail"
    )
    world.service = ApprovalDraftService(
        repository=world.repository,
        routes=lambda _name: world.route,
        accounts=MagicMock(status=status),
    )
    return status


async def test_the_draft_shows_the_sender_and_the_decision_is_bound_to_it(
    world: World, gmail: AsyncMock
) -> None:
    draft = await world.draft()

    gmail.assert_awaited_once_with("gmail", user_id=OWNER)
    assert draft.sender == "me@example.org"
    assert await world.check(draft.fingerprint) == ApprovedSender(connection="c1", account="hash")


@pytest.mark.parametrize("changes", [{"id": "c2"}, {"address": "other@example.org"}])
async def test_another_connection_or_address_needs_a_new_look(
    world: World, gmail: AsyncMock, changes: dict[str, str]
) -> None:
    seen = (await world.draft()).fingerprint
    gmail.return_value = ConnectionStatusDTO(
        integration="gmail", available=True, connection=replace(CONNECTION, **changes)
    )
    with pytest.raises(ApprovalDraftChangedError):
        await world.check(seen)


@pytest.mark.parametrize("connection", [None, replace(CONNECTION, active=False)])
async def test_without_a_working_connection_it_is_shown_and_not_approved(
    world: World, gmail: AsyncMock, connection: ConnectionDTO | None
) -> None:
    gmail.return_value = ConnectionStatusDTO(
        integration="gmail", available=True, connection=connection
    )
    draft = await world.draft()
    assert draft.sender is None and draft.fields == EMAIL
    with pytest.raises(ApprovalConnectionRequiredError):
        await world.check(draft.fingerprint)


@pytest.mark.parametrize("known", [True, False])
async def test_when_the_gateway_cannot_be_asked_nothing_is_shown_or_approved(
    world: World, gmail: AsyncMock, known: bool
) -> None:
    seen = (await world.draft()).fingerprint
    if known:
        gmail.side_effect = ConnectionsUnavailableError()
    else:
        world.route = SendRouteDTO(server="google-gmail", sandbox=None, needs_connection=None)
    with pytest.raises(ConnectionsUnavailableError):
        await world.draft()
    with pytest.raises(ConnectionsUnavailableError):
        await world.check(seen)


@pytest.mark.parametrize("field", ["cc", "bcc"])
async def test_from_gmail_copies_cannot_be_approved_yet(
    world: World, gmail: AsyncMock, field: str
) -> None:
    world.action.parameters[field] = ["second@example.org"]
    draft = await world.draft()
    assert draft.invalid_fields == (field,)
    with pytest.raises(ApprovalDraftInvalidError):
        await world.check(draft.fingerprint)
    await world.check(draft.fingerprint, {field: []})


@pytest.mark.parametrize(
    "to",
    [
        "\u0430nn@example.org",  # a Cyrillic letter
        "ann@ex\u0430mple.org",
        "Ann <ann@example.org>",
        "ann@example.org, b@example.org",
        "ann@example.org\nBcc: b@example.org",
        "ann@example",
    ],
)
def test_an_address_is_one_plain_address(to: str) -> None:
    assert invalid_fields("email_send", {**EMAIL, "to": to}) == ("to",)


def test_no_line_break_in_a_subject_and_no_hidden_character_in_a_text() -> None:
    assert invalid_fields("email_send", {**EMAIL, "subject": "a\nBcc: b@example.org"}) == (
        "subject",
    )
    assert invalid_fields("email_send", {**EMAIL, "body": "a\x00b"}) == ("body",)
    assert invalid_fields("email_send", {**EMAIL, "body": "a\n\tb"}) == ()
