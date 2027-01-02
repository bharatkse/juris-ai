"""Registration and login write no email address to the log."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from api.dependencies.auth import get_authentication_service
from api.dependencies.user import get_user_service
from application.services.auth import AuthenticationService
from core.exceptions.httpx import UserAlreadyExistsError
from main import app
from tests.unit.factories.user import UserFactory

MARKER = "marker.person@example.com"
PASSWORD = "Str0ng!passw0rd"


@pytest.mark.parametrize("outcome", ["registered", "duplicate", "unknown login"])
async def test_the_address_is_in_no_log_field(
    outcome: str, caplog: pytest.LogCaptureFixture
) -> None:
    users = MagicMock()
    users.create = AsyncMock(
        return_value=UserFactory.build(email=MARKER),
        side_effect=UserAlreadyExistsError() if outcome == "duplicate" else None,
    )
    repository = MagicMock(get_by_email=AsyncMock(return_value=None))
    app.dependency_overrides[get_user_service] = lambda: users
    app.dependency_overrides[get_authentication_service] = lambda: AuthenticationService(
        session=AsyncMock(),
        password_service=MagicMock(),
        user_repository=repository,
        refresh_token_repository=MagicMock(),
    )
    try:
        with caplog.at_level(logging.DEBUG):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                if outcome == "unknown login":
                    response = await client.post(
                        "/api/v1/auth/login", data={"username": MARKER, "password": PASSWORD}
                    )
                    repository.get_by_email.assert_awaited_once()
                else:
                    response = await client.post(
                        "/api/v1/users",
                        json={"email": MARKER, "password": PASSWORD, "confirm_password": PASSWORD},
                    )
                    users.create.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()

    assert (
        response.status_code == {"registered": 201, "duplicate": 409, "unknown login": 401}[outcome]
    )
    ours = [record for record in caplog.records if record.name.startswith(("api", "application"))]
    assert ours
    assert all(MARKER not in str(record.__dict__) for record in ours)
