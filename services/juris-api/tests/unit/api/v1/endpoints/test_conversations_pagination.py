"""
GET /conversations pagination bounds, through the real app and router, so
the 422 a client receives for an out-of-range offset/limit is what's
tested (same bounds as the memory and message lists).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from api.dependencies.auth import get_current_user
from api.dependencies.conversation import get_conversation_service
from core.constants import MAX_PAGE_SIZE
from main import app

USER = "user_" + "a" * 32


@pytest.fixture
def service() -> MagicMock:
    service = MagicMock()
    service.list = AsyncMock(return_value=([], 0))
    return service


@pytest.fixture
async def client(service: MagicMock) -> AsyncIterator[AsyncClient]:
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=USER, is_active=True)
    app.dependency_overrides[get_conversation_service] = lambda: service
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "offset=-1",
        "limit=0",
        f"limit={MAX_PAGE_SIZE + 1}",
        "limit=100000",
    ],
)
async def test_out_of_range_pagination_is_rejected(
    client: AsyncClient,
    service: MagicMock,
    query: str,
) -> None:
    response = await client.get(f"/api/v1/conversations?{query}")

    assert response.status_code == 422
    service.list.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "offset", "limit"),
    [
        ("", 0, 20),
        ("offset=0&limit=1", 0, 1),
        (f"offset=40&limit={MAX_PAGE_SIZE}", 40, MAX_PAGE_SIZE),
    ],
)
async def test_in_range_pagination_reaches_the_service(
    client: AsyncClient,
    service: MagicMock,
    query: str,
    offset: int,
    limit: int,
) -> None:
    response = await client.get(f"/api/v1/conversations?{query}")

    assert response.status_code == 200
    service.list.assert_awaited_once_with(user_id=USER, offset=offset, limit=limit)
    assert response.json()["data"]["pagination"] == {
        "offset": offset,
        "limit": limit,
        "total": 0,
        "has_more": False,
    }
