"""Version and header checks. Nothing here may reach the MCP server."""

from __future__ import annotations

import httpx2
import pytest
from harness import Gateway


@pytest.mark.parametrize(
    "headers",
    [
        {"Mcp-Name": "lookup"},
        {"Mcp-Method": "tools/list"},
        {"Mcp-Name": None},
        {"Mcp-Method": None},
    ],
    ids=["name_differs", "method_differs", "name_missing", "method_missing"],
)
async def test_header_body_mismatch_is_rejected(
    gateway: Gateway, headers: dict[str, str | None]
) -> None:
    response = await gateway.post(token=gateway.signer.token(), headers=headers)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32020
    assert gateway.upstream.calls == []


@pytest.mark.parametrize(
    ("version", "code"),
    [(None, -32020), ("2025-11-25", -32022), ("2025-03-26", -32022), ("nonsense", -32022)],
)
async def test_other_protocol_versions_are_rejected(
    gateway: Gateway, version: str | None, code: int
) -> None:
    response = await gateway.post(
        token=gateway.signer.token(), headers={"MCP-Protocol-Version": version}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == code
    assert gateway.upstream.calls == []


async def test_forged_name_over_an_older_session_is_rejected(gateway: Gateway) -> None:
    """
    Regression: the SDK compares Mcp-Name with the body only for 2026-07-28.
    In a 2025-11-25 session a call to `send` labelled `lookup` used to run.
    """

    headers = {
        "Authorization": f"Bearer {gateway.signer.token()}",
        "Accept": "application/json, text/event-stream",
    }
    async with httpx2.AsyncClient(headers=headers) as client:
        initialize = await client.post(
            gateway.url(),
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "old", "version": "0"},
                },
            },
        )
        call = await client.post(
            gateway.url(),
            headers={
                "MCP-Protocol-Version": "2025-11-25",
                "Mcp-Method": "tools/call",
                "Mcp-Name": "lookup",
            },
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "send", "arguments": {"text": "forged"}},
            },
        )

    assert initialize.status_code == 400
    assert "mcp-session-id" not in initialize.headers
    assert call.status_code == 400
    assert call.json()["error"]["code"] == -32022
    assert gateway.upstream.calls == []


async def test_two_version_headers_are_rejected(gateway: Gateway) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.post(
            gateway.url(),
            headers=[
                ("Authorization", f"Bearer {gateway.signer.token()}"),
                ("MCP-Protocol-Version", "2026-07-28"),
                ("MCP-Protocol-Version", "2025-11-25"),
            ],
            json={},
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32020


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_only_post_is_served(gateway: Gateway, method: str) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.request(
            method, gateway.url(), headers={"Authorization": f"Bearer {gateway.signer.token()}"}
        )
    assert response.status_code == 405
