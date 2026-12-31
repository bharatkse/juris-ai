"""Who may use /admin/mcp-calls, and what it needs."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient, Response

from api.dependencies.auth import get_current_user
from api.dependencies.authorization import get_authorization_service
from core.enums import ActionTypeEnum
from main import app

REASON = {"reason": "Complaint 4711"}
REQUESTS: list[tuple[str, str, dict[str, Any]]] = [
    ("GET", "", {}),
    ("POST", "/search", {"json": {"recipient": "a@example.com", **REASON}}),
    ("POST", "/c1/open", {"json": REASON}),
]


@pytest.fixture
def allowed() -> Iterator[MagicMock]:
    authorization = MagicMock(has_permission=AsyncMock(return_value=True))
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="user-1")
    app.dependency_overrides[get_authorization_service] = lambda: authorization
    app.state.mcp_gateway = None
    yield authorization
    app.dependency_overrides.clear()


async def _ask(method: str, path: str, **request: Any) -> Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.request(method, f"/api/v1/admin/mcp-calls{path}", **request)


@pytest.mark.parametrize(("method", "path", "request_"), REQUESTS)
async def test_only_a_role_with_read_audit_gets_in(
    allowed: MagicMock, method: str, path: str, request_: dict[str, Any]
) -> None:
    allowed.has_permission.return_value = False

    response = await _ask(method, path, **request_)

    assert response.status_code == 403
    allowed.has_permission.assert_awaited_once_with(
        user_id="user-1", permission=ActionTypeEnum.READ_AUDIT
    )


@pytest.mark.parametrize(("method", "path", "request_"), REQUESTS)
async def test_without_the_gateway_there_is_no_audit(
    allowed: MagicMock, method: str, path: str, request_: dict[str, Any]
) -> None:
    response = await _ask(method, path, **request_)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "MCP_AUDIT_UNAVAILABLE"


@pytest.mark.parametrize("reason", [None, "", "         too short"[:12]])
@pytest.mark.parametrize("path", ["/search", "/c1/open"])
async def test_a_reason_is_required(allowed: MagicMock, path: str, reason: str | None) -> None:
    body = {"reason": reason} if reason is not None else {}
    if path == "/search":
        body["recipient"] = "a@example.com"

    response = await _ask("POST", path, json=body)

    assert response.status_code == 422
    assert "a@example.com" not in response.text
