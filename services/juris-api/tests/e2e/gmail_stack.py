"""
juris-api -> mcp-gateway -> Google, for the e2e tests: the gateway as its own
process, and in Google's place the fake one of the gateway's tests
(services/mcp-gateway/tests/google_fake.py). Nothing reaches the internet.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import AsyncClient, Response
from juris_crypto import new_key_line
from pydantic import SecretStr

from config.mcp_gateway import MCPGatewaySettings
from config.settings import get_settings
from main import app as fastapi_app
from tests.e2e.processes import free_port, python_process, wait_for_port
from tests.e2e.test_mcp_gateway import SERVICES, MailServer, Stack, _clean_env
from wiring import mcp_gateway

CONNECTION = "/api/v1/connections/gmail"
SENDER = "asha@example.org"


@dataclass
class GmailStack(Stack):
    google_origin: str = ""

    async def change(self, **fields: Any) -> None:
        async with httpx2.AsyncClient() as client:
            (await client.post(f"{self.google_origin}/control", json=fields)).raise_for_status()

    async def seen(self) -> dict[str, Any]:
        async with httpx2.AsyncClient() as client:
            found: dict[str, Any] = (await client.get(f"{self.google_origin}/control")).json()
        return found

    async def emails(self) -> list[dict[str, Any]]:
        emails: list[dict[str, Any]] = (await self.seen())["emails"]
        return emails

    async def google_reached(self, request: str, times: int = 1) -> None:
        async with asyncio.timeout(15):
            while (await self.seen())["requests"].count(request) < times:
                await asyncio.sleep(0.05)

    async def sign_in(self, client: AsyncClient, user: dict) -> dict[str, str]:
        """What Google's POST to the callback address leads to."""

        started = await client.post(f"{CONNECTION}/start", headers=user["headers"])
        assert started.status_code == 200, started.text
        data = started.json()["data"]
        async with httpx2.AsyncClient() as google:
            posted = await google.post(
                f"{self.google_origin}/control/sign-in", json={"url": data["url"]}
            )
        return {"flow": data["flow"], **posted.json()}

    async def connect(self, client: AsyncClient, user: dict) -> None:
        answer = await self.finish(client, await self.sign_in(client, user))
        assert answer.json()["data"] == {"result": "connected"}, answer.text

    async def finish(self, client: AsyncClient, body: dict[str, str]) -> Response:
        # Without the user's token, as the web client's callback calls it.
        return await client.post(f"{CONNECTION}/finish", json=body)


@asynccontextmanager
async def running_gmail_stack(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, audit_env: dict[str, str]
) -> AsyncIterator[GmailStack]:
    """Must be entered before the app starts, which reads its settings then."""

    api_port, gateway_port, google_port = (free_port() for _ in range(3))
    google = f"http://127.0.0.1:{google_port}"
    # The sandbox server is registered too; no route leads to it, so none runs.
    unused = "http://127.0.0.1:1"
    key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    monkeypatch.setattr(mcp_gateway, "_CHECK_INTERVAL_S", 0.2)
    monkeypatch.setattr(
        get_settings(),
        "mcp_gateway",
        MCPGatewaySettings(
            MCP_GATEWAY_ENABLED=True,
            MCP_GATEWAY_URL=f"http://127.0.0.1:{gateway_port}",
            MCP_GATEWAY_ROUTES={"gmail": "google-gmail"},
            MCP_GATEWAY_SIGNING_KEY=SecretStr(key.decode()),
        ),
    )
    api = uvicorn.Server(
        uvicorn.Config(
            fastapi_app, host="127.0.0.1", port=api_port, lifespan="off", log_config=None
        )
    )
    api_task = asyncio.create_task(api.serve())
    google_log = tmp_path / "google.log"
    try:
        with python_process(
            ["tests/google_process.py", str(google_port)],
            cwd=SERVICES / "mcp-gateway",
            env=_clean_env(PYTHONPATH="src:tests"),
            log=google_log,
        ) as process:
            await wait_for_port(google_port, process, google_log)
            stack = GmailStack(
                mail=MailServer(),
                gateway_port=gateway_port,
                gateway_log=tmp_path / "gateway.log",
                gateway_env={
                    "PYTHONPATH": "src",
                    "MCP_GATEWAY_ENVIRONMENT": "testing",
                    "MCP_GATEWAY_JWKS_URL": (
                        f"http://127.0.0.1:{api_port}/api/v1/.well-known/jwks.json"
                    ),
                    "MCP_GATEWAY_UPSTREAM_URLS": f'{{"google-gmail": "{google}/mcp/v1", "sandbox-messaging": "{unused}/mcp"}}',
                    "MCP_GATEWAY_EGRESS_ALLOWLIST": f"{google}, {unused}",
                    "MCP_GATEWAY_ENABLED_SERVERS": "google-gmail",
                    "MCP_GATEWAY_RECIPIENT_ALLOWLIST": "client@example.org, second@example.org",
                    "MCP_GATEWAY_GOOGLE_CLIENT_ID": "client-id",
                    "MCP_GATEWAY_GOOGLE_CLIENT_SECRET": "marked-client-secret",
                    "MCP_GATEWAY_GOOGLE_REDIRECT_URI": (
                        "http://localhost:3100/api/connections/gmail/callback"
                    ),
                    "MCP_GATEWAY_GOOGLE_TOKEN_URL": f"{google}/token",
                    "MCP_GATEWAY_GOOGLE_REVOKE_URL": f"{google}/revoke",
                    "MCP_GATEWAY_GOOGLE_KEYS_URL": f"{google}/keys",
                    "MCP_GATEWAY_CONNECTION_KEYS": new_key_line("connection-1"),
                    "MCP_GATEWAY_LOG_LEVEL": "DEBUG",
                    **audit_env,
                },
                google_origin=google,
            )
            await stack.start_gateway()
            yield stack
            stack.stop_gateway()
    finally:
        api.should_exit = True
        await api_task
