"""
E2E: GET /conversations rejects out-of-range offset/limit with 422, the
same bounds as the memory and message lists. Run via `make test-e2e`.
"""

from __future__ import annotations

from httpx import AsyncClient


async def test_conversation_list_pagination_is_bounded(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    for query in ("offset=-1", "limit=0", "limit=100000"):
        response = await e2e_client.get(
            f"/api/v1/conversations?{query}",
            headers=registered_user["headers"],
        )
        assert response.status_code == 422, query
