"""
E2E: a message is approved only as it was shown. Every decision that sends
carries the fingerprint of the draft the user loaded; the stored draft, the
route and the decision are checked in one transaction on the real database.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import update

from adapters.observability import tracing
from adapters.observability.logger import _build_formatter
from adapters.observability.telemetry import SafeExceptionExporter
from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import session_factory
from core.dto.approval import SendRouteDTO
from core.enums import AgentActionStatusEnum
from main import app
from tests.e2e.deletion_helpers import delete_conversation
from tests.e2e.hitl_helpers import (
    DRAFT,
    DRAFTS,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    send_decision,
    sent_arguments,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import commit_decision_only, fetch_action

pytestmark = pytest.mark.asyncio

SANDBOX = SendRouteDTO(server="sandbox-messaging", sandbox=True)


@pytest.fixture
def mcp_calls() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def drafts() -> list[dict[str, Any]]:
    """What the agent proposes, one turn after another."""

    return [dict(DRAFT), dict(DRAFT)]


@pytest.fixture
def route(e2e_client: AsyncClient) -> Iterator[list[SendRouteDTO | None]]:
    """Where messages go; a test changes the first item."""

    current: list[SendRouteDTO | None] = [SANDBOX]
    with patch.object(app.state, "send_routes", lambda server: current[0]):
        yield current


@pytest_asyncio.fixture
async def approval_id(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    mcp_calls: list,
    drafts: list,
    route: list,
) -> AsyncIterator[str]:
    async with legal_agent_may_send():
        with scripted_boundaries([send_decision(drafts[0]), final_decision()], mcp_calls):
            approval = await start_pending_send(
                e2e_client, user=registered_user, conversation_id=conversation_id
            )
            yield approval["approval_id"]


async def _load(client: AsyncClient, approval_id: str, user: dict) -> Response:
    return await client.get(f"/api/v1/approvals/{approval_id}/draft", headers=user["headers"])


async def _decide(client: AsyncClient, approval_id: str, user: dict, **body: Any) -> Response:
    return await client.post(f"/api/v1/approvals/{approval_id}", json=body, headers=user["headers"])


async def _still_waiting(client: AsyncClient, approval_id: str, user: dict) -> None:
    """Nothing was decided: the draft of a decided approval isn't given out."""

    assert (await _load(client, approval_id, user)).status_code == 200
    assert (await fetch_action(approval_id)).status is not AgentActionStatusEnum.EXECUTING


async def _store(approval_id: str, parameters: dict[str, Any]) -> None:
    action = await fetch_action(approval_id)
    async with session_factory() as session:
        await session.execute(
            update(AgentAction).where(AgentAction.id == action.id).values(parameters=parameters)
        )
        await session.commit()


@pytest.mark.parametrize("tool_name", sorted(DRAFTS))
async def test_the_fields_shown_are_the_fields_sent(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    route: list,
    mcp_calls: list,
    tool_name: str,
) -> None:
    async with legal_agent_may_send():
        decisions = [send_decision(tool_name=tool_name), final_decision()]
        with scripted_boundaries(decisions, mcp_calls):
            approval = await start_pending_send(
                e2e_client, user=registered_user, conversation_id=conversation_id
            )
            # The card's own data holds no message: it is loaded from here only.
            assert not set(approval) & {"fields", "payload", "parameters", "fingerprint"}
            loaded = await _load(e2e_client, approval["approval_id"], registered_user)
            assert loaded.status_code == 200, loaded.text
            assert loaded.headers["cache-control"] == "no-store"
            draft = loaded.json()["data"]
            assert draft["route"] == {
                "server": "sandbox-messaging",
                "sandbox": True,
                "needs_connection": False,
            }
            assert mcp_calls == []

            decided = await _decide(
                e2e_client,
                approval["approval_id"],
                registered_user,
                decision="approve",
                draft_fingerprint=draft["fingerprint"],
            )
    assert decided.status_code == 200, decided.text
    assert [call["arguments"] for call in mcp_calls] == [sent_arguments(DRAFTS[tool_name])]
    assert draft["fields"] == DRAFTS[tool_name]


@pytest.mark.parametrize("decision", ["approve", "edit"])
@pytest.mark.parametrize(
    ("fingerprint", "status", "code"),
    [
        (None, 422, "VALIDATION_ERROR"),
        ("short", 409, "APPROVAL_DRAFT_CHANGED"),
        ("0" * 64, 409, "APPROVAL_DRAFT_CHANGED"),
    ],
)
async def test_without_the_fingerprint_of_this_draft_nothing_is_decided(
    e2e_client: AsyncClient,
    registered_user: dict,
    approval_id: str,
    mcp_calls: list,
    decision: str,
    fingerprint: str | None,
    status: int,
    code: str,
) -> None:
    body: dict[str, Any] = {"decision": decision, "draft_fingerprint": fingerprint}
    if decision == "edit":
        body["edited_payload"] = {"subject": "Changed"}

    refused = await _decide(e2e_client, approval_id, registered_user, **body)

    assert (refused.status_code, refused.json()["error"]["code"]) == (status, code)
    assert mcp_calls == []
    await _still_waiting(e2e_client, approval_id, registered_user)


async def test_another_approvals_fingerprint_is_refused(
    e2e_client: AsyncClient, registered_user: dict, approval_id: str, mcp_calls: list
) -> None:
    created = await e2e_client.post(
        "/api/v1/conversations", json={"title": "Second"}, headers=registered_user["headers"]
    )
    with scripted_boundaries([send_decision()], mcp_calls):
        other = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=created.json()["data"]["id"]
        )
    # The same text in both: only the approval differs.
    drafts = [
        (await _load(e2e_client, each, registered_user)).json()["data"]
        for each in (approval_id, other["approval_id"])
    ]
    assert drafts[0]["fields"] == drafts[1]["fields"]

    refused = await _decide(
        e2e_client,
        approval_id,
        registered_user,
        decision="approve",
        draft_fingerprint=drafts[1]["fingerprint"],
    )
    assert refused.json()["error"]["code"] == "APPROVAL_DRAFT_CHANGED"
    assert mcp_calls == []


@pytest.mark.parametrize("changed", ["route", "no route", "message"])
async def test_a_change_after_loading_is_refused(
    e2e_client: AsyncClient,
    registered_user: dict,
    approval_id: str,
    mcp_calls: list,
    route: list,
    changed: str,
) -> None:
    draft = (await _load(e2e_client, approval_id, registered_user)).json()["data"]
    if changed == "message":
        await _store(approval_id, {**DRAFT, "to": "someone-else@example.org"})
    else:
        route[0] = None if changed == "no route" else SendRouteDTO(server="gmail", sandbox=False)

    refused = await _decide(
        e2e_client,
        approval_id,
        registered_user,
        decision="approve",
        draft_fingerprint=draft["fingerprint"],
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "APPROVAL_DRAFT_CHANGED")
    assert mcp_calls == []
    await _still_waiting(e2e_client, approval_id, registered_user)


async def test_two_approvals_at_once_send_once(
    e2e_client: AsyncClient, registered_user: dict, approval_id: str, mcp_calls: list
) -> None:
    draft = (await _load(e2e_client, approval_id, registered_user)).json()["data"]
    answers = await asyncio.gather(
        *(
            _decide(
                e2e_client,
                approval_id,
                registered_user,
                decision="approve",
                draft_fingerprint=draft["fingerprint"],
            )
            for _ in range(2)
        )
    )
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    assert [call["arguments"] for call in mcp_calls] == [sent_arguments(DRAFT)]


async def test_an_edit_that_breaks_the_rules_leaves_the_approval_open(
    e2e_client: AsyncClient, registered_user: dict, approval_id: str, mcp_calls: list
) -> None:
    for edited, names in (({"to": ""}, ["to"]), ({"reply_to": "x@example.org"}, ["other"])):
        refused = await _decide(
            e2e_client, approval_id, registered_user, decision="edit", edited_payload=edited
        )
        error = refused.json()["error"]
        assert (refused.status_code, error["code"]) == (422, "APPROVAL_DRAFT_INVALID")
        assert sorted(error["details"]["fields"]) == names
        assert "example.org" not in refused.text
    assert mcp_calls == []

    good = await _decide(
        e2e_client,
        approval_id,
        registered_user,
        decision="edit",
        edited_payload={"subject": "Case 84021, second notice"},
    )
    assert good.status_code == 200, good.text
    assert mcp_calls[0]["arguments"] == sent_arguments(
        {**DRAFT, "subject": "Case 84021, second notice"}
    )


async def test_an_old_draft_that_no_longer_fits_can_only_be_rejected(
    e2e_client: AsyncClient, registered_user: dict, approval_id: str, mcp_calls: list
) -> None:
    await _store(approval_id, {**DRAFT, "priority": "high"})
    draft = (await _load(e2e_client, approval_id, registered_user)).json()["data"]
    assert draft["fields"]["priority"] == "high"
    assert draft["invalid_fields"] == ["other"]

    refused = await _decide(e2e_client, approval_id, registered_user, decision="approve")
    assert refused.json()["error"]["code"] == "APPROVAL_DRAFT_INVALID"
    rejected = await _decide(e2e_client, approval_id, registered_user, decision="reject")
    assert rejected.status_code == 200, rejected.text
    assert mcp_calls == []


async def test_only_the_owner_can_load_it(
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
    conversation_id: str,
    approval_id: str,
) -> None:
    async def status(user: dict, which: str = approval_id) -> tuple[int, str]:
        answer = await _load(e2e_client, which, user)
        assert DRAFT["to"] not in answer.text
        return answer.status_code, answer.json()["error"]["code"]

    assert (await status(second_registered_user)) == (403, "FORBIDDEN")
    async with session_factory() as session:
        await session.execute(
            update(User).where(User.id == second_registered_user["user_id"]).values(role="admin")
        )
        await session.commit()
    assert (await status(second_registered_user)) == (403, "FORBIDDEN")
    assert (await status({"headers": {}}))[0] == 401
    unknown = f"appr_{uuid4().hex}"
    assert (await status(registered_user, unknown)) == (404, "APPROVAL_NOT_FOUND")

    await delete_conversation(e2e_client, conversation_id, registered_user)
    assert (await status(registered_user)) == (409, "APPROVAL_CONVERSATION_DELETED")


async def test_it_can_be_loaded_while_a_retry_would_still_send_it(
    e2e_client: AsyncClient, registered_user: dict, approval_id: str, mcp_calls: list
) -> None:
    await commit_decision_only(approval_id, registered_user["user_id"])
    loaded = await _load(e2e_client, approval_id, registered_user)
    assert loaded.status_code == 200, loaded.text

    resumed = await e2e_client.post(
        f"/api/v1/approvals/{approval_id}/resume", headers=registered_user["headers"]
    )
    assert resumed.status_code == 200, resumed.text
    assert [call["arguments"] for call in mcp_calls] == [
        sent_arguments(loaded.json()["data"]["fields"])
    ]
    gone = await _load(e2e_client, approval_id, registered_user)
    assert (gone.status_code, gone.json()["error"]["code"]) == (409, "APPROVAL_ALREADY_DECIDED")


async def test_the_message_is_in_no_log_and_no_trace(
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
    approval_id: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = f"marked{uuid4().hex}"
    marked = {"to": f"{marker}@example.org", "subject": marker, "body": marker}
    await _store(approval_id, marked)
    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SafeExceptionExporter(exported)))
    monkeypatch.setattr(tracing, "get_application_tracer", lambda: provider.get_tracer("test"))

    with caplog.at_level(logging.DEBUG):
        draft = (await _load(e2e_client, approval_id, registered_user)).json()["data"]
        assert draft["fields"] == marked
        await _load(e2e_client, approval_id, second_registered_user)
        for body in (
            {"decision": "approve", "draft_fingerprint": "0" * 64},
            {"decision": "approve", "draft_fingerprint": None},
            {"decision": "edit", "edited_payload": {"to": "", "subject": marker}},
            {"decision": "edit", "edited_payload": {marker: marker}},
            {"decision": "approve", "draft_fingerprint": draft["fingerprint"]},
        ):
            last = await _decide(e2e_client, approval_id, registered_user, **body)
        assert last.status_code == 200, last.text

    assert caplog.records
    for fmt in ("json", "text"):
        formatter = _build_formatter(fmt)
        for record in caplog.records:
            line = formatter.format(record)
            assert marker not in line, record.name
            assert draft["fingerprint"] not in line, record.name
    for span in exported.get_finished_spans():
        assert marker not in span.to_json(), span.name
