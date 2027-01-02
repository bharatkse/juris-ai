"""Who may start a model call, by role, against the real access policy."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import ASGITransport, AsyncClient

from api.dependencies.approval import get_approval_lifecycle_service
from api.dependencies.auth import get_current_user
from api.dependencies.authorization import (
    bind_library_acl,
    get_authorization_service,
    require_generate,
)
from api.dependencies.chat import get_chat_service
from api.dependencies.hitl_resume import (
    get_hitl_resume_service,
    get_send_confirmation_service,
)
from api.dependencies.rate_limit import enforce_usage_limits
from api.v1.routers import api_router
from application.authorization.rbac.resolver import RBACService
from main import app
from wiring.factories.access_policy import feature_flags, get_policy_engine

FORM = {"data": {"conversation_id": "conv_" + "0" * 32, "message": "What is Article 21?"}}
APPROVAL = "/api/v1/approvals/appr_" + "0" * 32
REQUESTS: list[tuple[str, dict[str, Any]]] = [
    ("/api/v1/chat", FORM),
    ("/api/v1/chat/stream", FORM),
    (APPROVAL, {"json": {"decision": "approve", "draft_fingerprint": "f" * 64}}),
    (f"{APPROVAL}/resume", {}),
]


class _Reached(Exception):
    """The request got past the permission check, to the service."""


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    state = SimpleNamespace(role="member", limits=MagicMock(), reached=MagicMock())
    rbac = RBACService(
        engine=get_policy_engine(),
        role_of=AsyncMock(side_effect=lambda _: state.role),
        flags=feature_flags,
    )

    def service() -> Any:
        state.reached()
        raise _Reached

    # The services are built only after the permission check.
    app.dependency_overrides |= {
        get_current_user: lambda: SimpleNamespace(id="user-1", role=state.role),
        get_authorization_service: lambda: SimpleNamespace(has_permission=rbac.has_permission),
        enforce_usage_limits: lambda: state.limits(),
        bind_library_acl: lambda: None,
        get_chat_service: service,
        get_approval_lifecycle_service: service,
        get_hitl_resume_service: service,
    }
    yield state
    app.dependency_overrides.clear()


async def _post(path: str, request: dict[str, Any]) -> Any:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, **request)


@pytest.mark.parametrize("role", ["auditor", "Member", "", None])
@pytest.mark.parametrize(("path", "request_"), REQUESTS)
async def test_a_role_the_policy_does_not_know_starts_no_model_call(
    world: SimpleNamespace, path: str, request_: dict[str, Any], role: str | None
) -> None:
    world.role = role

    response = await _post(path, request_)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CHAT_NOT_PERMITTED"
    world.reached.assert_not_called()
    world.limits.assert_not_called()


@pytest.mark.parametrize("role", ["reader", "member", "admin"])
@pytest.mark.parametrize(("path", "request_"), REQUESTS)
async def test_every_role_of_the_policy_gets_through(
    world: SimpleNamespace, path: str, request_: dict[str, Any], role: str
) -> None:
    world.role = role

    with pytest.raises(_Reached):
        await _post(path, request_)


def _calls(dependant: Dependant) -> set[Any]:
    return {dependant.call}.union(*(_calls(sub) for sub in dependant.dependencies))


def test_every_route_that_can_run_a_turn_checks_the_role() -> None:
    """A new route with one of these services must have the check too."""

    turns = {get_chat_service, get_hitl_resume_service, get_send_confirmation_service}
    routes = {}
    for context in iter_route_contexts(api_router.routes):
        route = context.route
        if isinstance(route, APIRoute) and (calls := _calls(route.dependant)) & turns:
            routes[context.path] = require_generate in calls

    assert routes == dict.fromkeys(
        (
            "/api/v1/chat",
            "/api/v1/chat/stream",
            "/api/v1/approvals/{approval_id}",
            "/api/v1/approvals/{approval_id}/resume",
            "/api/v1/approvals/{approval_id}/confirmation",
        ),
        True,
    )
