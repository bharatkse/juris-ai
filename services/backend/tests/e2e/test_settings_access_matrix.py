"""
E2E: who may call each settings admin route (require_settings_admin), by
role, with SETTINGS_OPEN_TO_ALL_USERS off and on.

Off: only a role granting manage_settings (admin) gets past the check;
reader, member and a user whose role has no row get 403. On: every
signed-in user gets what the admin gets. The admin's status per route is
pinned too, so a change in what the check lets through shows up here.

No request changes anything: path values are invalid (422 or 404) and
every body is a JSON array, which no route accepts (422). So the admin's
statuses come only from reads and validation, and no LLM is called.

ROUTES must list every route that depends on require_settings_admin
(test_routes_cover_every_settings_admin_route).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from httpx import AsyncClient
from sqlalchemy import update

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import session_factory
from api.dependencies.system_settings import require_settings_admin
from api.v1.endpoints import llm_settings, system_settings, token_usage
from config.settings import get_settings

API = "/api/v1"

# (method, path, sends a body, the admin's status).
ROUTES: list[tuple[str, str, bool, int]] = [
    ("GET", "/settings/llm/providers", False, 200),
    ("POST", "/settings/llm/providers/nope/sync", False, 422),
    ("POST", "/settings/llm/models/lpm_nope/check", False, 404),
    ("GET", "/settings/llm/defaults", False, 200),
    ("PUT", "/settings/llm/defaults/nope", True, 422),
    ("GET", "/settings/llm/key-encryption", False, 200),
    ("PUT", "/settings/llm/keys/nope", True, 422),
    ("DELETE", "/settings/llm/keys/nope", False, 422),
    ("POST", "/settings/llm/keys/nope/test", False, 422),
    ("GET", "/admin/settings", False, 200),
    ("POST", "/admin/settings/test-local-llm", True, 422),
    ("GET", "/admin/settings/quota", False, 200),
    ("PUT", "/admin/settings/quota", True, 422),
    ("GET", "/admin/settings/nope.key", False, 404),
    ("PATCH", "/admin/settings/nope.key", True, 422),
    ("DELETE", "/admin/settings/nope.key", False, 422),
    ("GET", "/admin/usage/users", False, 200),
    ("GET", "/admin/usage/queries/nope", False, 404),
    ("POST", "/admin/usage/users/user_nope/reset", False, 422),
]

# The route templates ROUTES stands for, as the routers declare them.
TEMPLATES = {
    ("GET", "/settings/llm/providers"),
    ("POST", "/settings/llm/providers/{provider}/sync"),
    ("POST", "/settings/llm/models/{model_id}/check"),
    ("GET", "/settings/llm/defaults"),
    ("PUT", "/settings/llm/defaults/{role}"),
    ("GET", "/settings/llm/key-encryption"),
    ("PUT", "/settings/llm/keys/{provider}"),
    ("DELETE", "/settings/llm/keys/{provider}"),
    ("POST", "/settings/llm/keys/{provider}/test"),
    ("GET", "/admin/settings"),
    ("POST", "/admin/settings/test-local-llm"),
    ("GET", "/admin/settings/quota"),
    ("PUT", "/admin/settings/quota"),
    ("GET", "/admin/settings/{key}"),
    ("PATCH", "/admin/settings/{key}"),
    ("DELETE", "/admin/settings/{key}"),
    ("GET", "/admin/usage/users"),
    ("GET", "/admin/usage/queries/{request_id}"),
    ("POST", "/admin/usage/users/{user_id}/reset"),
}

ROLES = ["reader", "member", "admin", "no-role-row"]


def _depends_on_admin(dependant: Dependant) -> bool:
    return dependant.call is require_settings_admin or any(
        _depends_on_admin(sub) for sub in dependant.dependencies
    )


def test_routes_cover_every_settings_admin_route() -> None:
    declared = {
        (method, route.path)
        for module in (llm_settings, system_settings, token_usage)
        for route in module.router.routes
        if isinstance(route, APIRoute) and _depends_on_admin(route.dependant)
        for method in route.methods
    }

    assert declared == TEMPLATES
    assert len(ROUTES) == len(TEMPLATES)


async def _set_role(user_id: str, role: str) -> None:
    async with session_factory() as session:
        await session.execute(update(User).where(User.id == user_id).values(role=role))
        await session.commit()


async def _statuses(client: AsyncClient, headers: dict[str, str]) -> dict[str, int]:
    statuses = {}
    for method, path, body, _ in ROUTES:
        response = await client.request(
            method, f"{API}{path}", headers=headers, json=[] if body else None
        )
        statuses[f"{method} {path}"] = response.status_code
    return statuses


@pytest.mark.parametrize("open_to_all", [False, True], ids=["override-off", "override-on"])
async def test_settings_admin_routes_by_role(
    e2e_client: AsyncClient,
    register_user: Callable[[], Awaitable[dict]],
    monkeypatch: pytest.MonkeyPatch,
    open_to_all: bool,
) -> None:
    monkeypatch.setattr(get_settings().security, "SETTINGS_OPEN_TO_ALL_USERS", open_to_all)
    admin_statuses = {f"{method} {path}": status for method, path, _, status in ROUTES}

    for role in ROLES:
        user = await register_user()
        stored = f"e2e-{uuid.uuid4().hex[:12]}" if role == "no-role-row" else role
        await _set_role(user["user_id"], stored)

        statuses = await _statuses(e2e_client, user["headers"])
        capabilities = await e2e_client.get(f"{API}/capabilities", headers=user["headers"])

        may_manage = open_to_all or role == "admin"
        expected = admin_statuses if may_manage else dict.fromkeys(admin_statuses, 403)
        assert statuses == expected, role
        assert capabilities.status_code == 200, capabilities.text
        assert capabilities.json()["data"]["can_manage_settings"] is may_manage, role
