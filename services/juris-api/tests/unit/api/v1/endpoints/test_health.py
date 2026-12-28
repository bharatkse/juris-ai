"""
Unit tests for health API endpoint.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.request_context import RequestContextMiddleware
from api.utilities.api_response import ApiResponse
from api.v1.endpoints.health import health, router
from core.request_context import RequestContext


@pytest.mark.asyncio
async def test_health_returns_application_health() -> None:
    """
    It should return application health information.
    """

    context = RequestContext()

    response = await health(
        context=context,
        mcp_gateway=None,
    )

    assert isinstance(
        response,
        ApiResponse,
    )

    assert response.status_code == 200


@pytest.mark.asyncio
@patch("api.v1.endpoints.health.ApiResponse")
async def test_health_builds_expected_response(
    mock_api_response: MagicMock,
) -> None:
    """
    It should build the expected API response.
    """

    context = RequestContext()

    expected_metadata = context.to_metadata()

    with patch.object(
        RequestContext,
        "to_metadata",
        return_value=expected_metadata,
    ) as mock_to_metadata:
        await health(
            context=context,
            mcp_gateway=None,
        )

    from api.v1.endpoints.health import settings

    mock_api_response.assert_called_once_with(
        success=True,
        status_code=200,
        data={
            "status": "healthy",
            "service": settings.app.APP_NAME,
            "version": settings.app.APP_VERSION,
            "environment": settings.app.ENVIRONMENT,
        },
        metadata=expected_metadata,
    )

    mock_to_metadata.assert_called_once_with()


@pytest.fixture
def app() -> Iterator[FastAPI]:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    app.include_router(router)
    yield app


def test_gateway_state_is_left_out_while_it_is_off(app: FastAPI) -> None:
    app.state.mcp_gateway = None
    assert "mcp_gateway" not in TestClient(app).get("/health").json()["data"]


@pytest.mark.parametrize("state", ["ready", "unavailable", "refused"])
def test_an_unavailable_gateway_is_shown_but_the_api_stays_healthy(
    app: FastAPI, state: str
) -> None:
    app.state.mcp_gateway = SimpleNamespace(status=lambda: {"gmail": state})

    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "healthy"
    assert response.json()["data"]["mcp_gateway"] == {"gmail": state}
