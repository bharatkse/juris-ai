"""Who may use /admin/send-switches, and what a change needs."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient, Response

from api.dependencies.auth import get_current_user
from api.dependencies.authorization import get_authorization_service
from core.dto.clients.send_switches import SendSwitchesDTO
from core.enums import ActionTypeEnum
from main import app

CHANGE: dict[str, Any] = {"blocked": True, "reason": "Incident 4711"}
REQUESTS: list[tuple[str, dict[str, Any]]] = [("GET", {}), ("POST", {"json": CHANGE})]


@pytest.fixture
def allowed() -> Iterator[MagicMock]:
    authorization = MagicMock(has_permission=AsyncMock(return_value=True))
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="user-1")
    app.dependency_overrides[get_authorization_service] = lambda: authorization
    app.state.mcp_gateway = None
    yield authorization
    app.dependency_overrides.clear()
    app.state.mcp_gateway = None


async def _ask(method: str, **request: Any) -> Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.request(method, "/api/v1/admin/send-switches", **request)


@pytest.mark.parametrize(("method", "request_"), REQUESTS)
async def test_only_a_role_with_manage_sends_gets_in(
    allowed: MagicMock, method: str, request_: dict[str, Any]
) -> None:
    allowed.has_permission.return_value = False

    assert (await _ask(method, **request_)).status_code == 403
    allowed.has_permission.assert_awaited_once_with(
        user_id="user-1", permission=ActionTypeEnum.MANAGE_SENDS
    )


@pytest.mark.parametrize(("method", "request_"), REQUESTS)
async def test_without_the_gateway_there_are_no_switches(
    allowed: MagicMock, method: str, request_: dict[str, Any]
) -> None:
    response = await _ask(method, **request_)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SEND_SWITCHES_UNAVAILABLE"


@pytest.mark.parametrize(
    "body",
    [
        {"blocked": True},
        {**CHANGE, "reason": "  short   "},
        {**CHANGE, "blocked": "true"},
        {**CHANGE, "tool": "send_message"},
        {**CHANGE, "sever": "mail"},
    ],
    ids=["no_reason", "short_reason", "not_a_bool", "tool_without_server", "typo"],
)
async def test_a_change_must_be_clear(allowed: MagicMock, body: dict[str, Any]) -> None:
    change = AsyncMock()
    app.state.mcp_gateway = SimpleNamespace(switches=SimpleNamespace(change=change))
    assert (await _ask("POST", json=body)).status_code == 422
    change.assert_not_called()


async def test_a_change_is_made_for_the_signed_in_admin(allowed: MagicMock) -> None:
    change = AsyncMock(
        return_value=SendSwitchesDTO(blocked_by_setting=False, switches=[], running=3)
    )
    app.state.mcp_gateway = SimpleNamespace(switches=SimpleNamespace(change=change))

    response = await _ask("POST", json={**CHANGE, "server": "mail"})

    assert response.json()["data"]["running"] == 3
    change.assert_awaited_once_with(
        server="mail", tool=None, blocked=True, reason="Incident 4711", admin_id="user-1"
    )
