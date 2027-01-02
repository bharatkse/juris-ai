"""
Routing by flag, and when a routed server may be used: only once the gateway
has said what is behind it. The app itself starts without the gateway.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from adapters.clients.mcp.client import MCPClientImpl
from adapters.clients.mcp.gateway_client import GatewayMCPClient
from config.mcp_gateway import MCPGatewaySettings
from core.enums import EnvironmentEnum
from core.exceptions.mcp import MCPServerNotConfiguredError, MCPToolCallError
from wiring.factories.mcp import build_mcp_registry
from wiring.factories.registries import create_registries
from wiring.factories.tools import register_tools
from wiring.mcp_gateway import CallTokens, McpGateway, build_mcp_gateway

SIGNING_KEY = (
    ec.generate_private_key(ec.SECP256R1())
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    .decode()
)


def _settings(
    *, enabled: bool = True, environment: EnvironmentEnum = EnvironmentEnum.DEVELOPMENT
) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(ENVIRONMENT=environment),
        conversations=SimpleNamespace(CONVERSATION_PURGE_DAYS=30),
        llm=SimpleNamespace(
            mcp_rag_server_url="http://rag/mcp",
            MCP_GMAIL_SERVER_URL="http://gmail/mcp",
            MCP_SLACK_SERVER_URL="http://slack/mcp",
        ),
        mcp_gateway=MCPGatewaySettings(
            MCP_GATEWAY_ENABLED=enabled,
            MCP_GATEWAY_URL="http://gateway:8010/",
            MCP_GATEWAY_ROUTES={"gmail": "sandbox-messaging"},
            MCP_GATEWAY_SIGNING_KEY=SIGNING_KEY,
        ),
    )


class Access:
    """RBACService as the gateway wiring uses it."""

    policy_version = "policy-1"

    async def role_of(self, *, user_id: str) -> str | None:
        return "member" if user_id == "user-1" else None


ACCESS: Any = Access()


class Metadata:
    """The gateway's metadata and health; both can change while running."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.audit: Any = {"state": "ok", "retention_days": 30}

    def transport(self) -> httpx2.MockTransport:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path == "/health":
                assert "authorization" not in request.headers
                if self.audit is None:
                    raise httpx2.ConnectError("down")
                return httpx2.Response(200, json={"status": "ok", "audit": self.audit})
            assert request.url.path == (
                "/.well-known/oauth-protected-resource/servers/sandbox-messaging/mcp"
            )
            assert "authorization" not in request.headers
            if self.answer is None:
                raise httpx2.ConnectError("down")
            if isinstance(self.answer, int):
                return httpx2.Response(self.answer)
            return httpx2.Response(200, json=self.answer)

        return httpx2.MockTransport(handler)


SANDBOX = {
    "juris_sandbox": True,
    "juris_needs_connection": False,
    "juris_policy_version": "policy-1",
}
REAL = {"juris_sandbox": False, "juris_needs_connection": False, "juris_policy_version": "policy-1"}
NOT_CONFIRMED = {
    "down": None,
    "http_500": 500,
    "unknown_server": 404,
    "not_stated": {},
    "not_a_boolean": {"juris_sandbox": "false"},
}


def _gateway(
    answer: Any, *, production: bool = False, purge_days: int | None = 30
) -> tuple[McpGateway, Metadata]:
    settings = _settings()
    metadata = Metadata(answer)
    built = build_mcp_gateway(settings=settings, access=ACCESS)
    assert built is not None
    return (
        McpGateway(
            settings=settings.mcp_gateway,
            tokens=built.tokens,
            access=ACCESS,
            production=production,
            transport=metadata.transport(),
            check_interval_s=0.01,
            purge_days=purge_days,
        ),
        metadata,
    )


async def _until(condition: Any) -> None:
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.005)


# --- Routing -------------------------------------------------------------------


def test_flag_off_calls_every_server_directly() -> None:
    settings = _settings(enabled=False)
    gateway = build_mcp_gateway(settings=settings, access=ACCESS)
    assert gateway is None

    registry = build_mcp_registry(settings=settings, mcp_gateway=gateway)
    for name in ("gmail", "slack", "rag-server"):
        assert registry.is_available(server_name=name)
        assert type(registry.client_for(server_name=name)) is MCPClientImpl
        assert registry.get_config(server_name=name).url == f"http://{name.split('-')[0]}/mcp"


async def test_flag_on_routes_only_the_mapped_server() -> None:
    gateway, _ = _gateway(SANDBOX)
    await gateway.check()
    registry = build_mcp_registry(settings=_settings(), mcp_gateway=gateway)

    client = registry.client_for(server_name="gmail")
    assert isinstance(client, GatewayMCPClient)
    assert client._url == "http://gateway:8010/servers/sandbox-messaging/mcp"
    # Its direct address is gone, so nothing can fall back to it.
    with pytest.raises(MCPServerNotConfiguredError):
        registry.get_config(server_name="gmail")

    assert type(registry.client_for(server_name="slack")) is MCPClientImpl


def test_environment_decides_whether_it_is_production() -> None:
    production = build_mcp_gateway(
        settings=_settings(environment=EnvironmentEnum.PRODUCTION), access=ACCESS
    )
    development = build_mcp_gateway(settings=_settings(), access=ACCESS)
    assert production is not None and production._production
    assert development is not None and not development._production


# --- Starting without the gateway ------------------------------------------------


@pytest.mark.parametrize("production", [False, True])
@pytest.mark.parametrize("answer", NOT_CONFIRMED.values(), ids=NOT_CONFIRMED)
async def test_starts_unconfirmed_with_the_route_unavailable(answer: Any, production: bool) -> None:
    gateway, _ = _gateway(answer, production=production)

    await gateway.start()
    try:
        assert not gateway.is_ready("gmail")
        assert gateway.status() == {"gmail": "unavailable"}
    finally:
        await gateway.stop()


async def test_becomes_ready_and_unavailable_without_a_restart(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gateway, metadata = _gateway(None)
    with caplog.at_level(logging.INFO):
        await gateway.start()
        metadata.answer = SANDBOX
        await _until(lambda: gateway.is_ready("gmail"))
        await asyncio.sleep(0.05)
        metadata.answer = None
        await _until(lambda: not gateway.is_ready("gmail"))
        await gateway.stop()

    # One line per change, however many checks ran.
    states = [getattr(record, "state", None) for record in caplog.records]
    assert [state for state in states if state] == ["unavailable", "ready", "unavailable"]


async def test_production_uses_a_confirmed_real_server() -> None:
    gateway, _ = _gateway(REAL, production=True)
    await gateway.start()
    assert gateway.status() == {"gmail": "ready"}
    await gateway.stop()


async def test_production_does_not_start_on_a_confirmed_sandbox() -> None:
    gateway, _ = _gateway(SANDBOX, production=True)
    with pytest.raises(RuntimeError, match="gmail.*refusing to start in production"):
        await gateway.start()


async def test_sandbox_found_after_a_production_start_is_refused_for_good() -> None:
    gateway, metadata = _gateway(None, production=True)
    await gateway.start()
    metadata.answer = SANDBOX
    await _until(lambda: gateway.status() == {"gmail": "refused"})
    assert not gateway.is_ready("gmail")
    await gateway.stop()


@pytest.mark.parametrize("version", ["policy-2", "", None])
async def test_another_policy_version_makes_the_route_unavailable_until_it_matches(
    version: str | None,
) -> None:
    gateway, metadata = _gateway({**SANDBOX, "juris_policy_version": version})
    await gateway.start()
    try:
        assert gateway.status() == {"gmail": "policy_mismatch"}
        assert not gateway.is_ready("gmail")
        metadata.answer = SANDBOX
        await _until(lambda: gateway.is_ready("gmail"))
    finally:
        await gateway.stop()


async def test_policy_mismatch_does_not_hide_a_sandbox_in_production() -> None:
    gateway, _ = _gateway(
        {"juris_sandbox": True, "juris_needs_connection": False, "juris_policy_version": "x"},
        production=True,
    )
    with pytest.raises(RuntimeError, match="refusing to start in production"):
        await gateway.start()


async def test_tokens_carry_the_stored_role_and_the_policy_version() -> None:
    gateway, _ = _gateway(SANDBOX)
    tokens = CallTokens(issuer=gateway.tokens, access=ACCESS)

    token = await tokens.issue(user_id="user-1", agent="legal")
    claims = jwt.decode(token, options={"verify_signature": False})
    assert (claims["sub"], claims["role"], claims["agent"], claims["policy_version"]) == (
        "user-1",
        "member",
        "legal",
        "policy-1",
    )
    with pytest.raises(ValueError):
        await tokens.issue(user_id="deleted-user", agent="legal")


async def test_active_map_is_logged_without_secrets(caplog: pytest.LogCaptureFixture) -> None:
    gateway, _ = _gateway(None)
    with caplog.at_level(logging.INFO):
        await gateway.start()
        await gateway.stop()

    assert "gmail -> sandbox-messaging" in caplog.text
    logged = " ".join(str(vars(record)) for record in caplog.records)
    assert "PRIVATE KEY" not in logged
    assert SIGNING_KEY.splitlines()[1] not in logged


# --- The audit -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("audit", "within_30_days"),
    [
        ({"state": "ok", "retention_days": 30}, True),
        ({"state": "degraded", "retention_days": 7}, True),
        ({"state": "ok", "retention_days": 31}, False),
        # Erasing doesn't work there.
        ({"state": "ok", "retention_days": None}, False),
        ({"state": "ok", "retention_days": True}, False),
        ({"state": "ok", "retention_days": "30"}, False),
        # An older gateway, or none.
        ({}, False),
        (None, False),
    ],
)
async def test_erasing_in_time_must_be_known(
    audit: Any, within_30_days: bool, caplog: pytest.LogCaptureFixture
) -> None:
    gateway, metadata = _gateway(SANDBOX)
    assert not gateway.erases_within(30)
    metadata.audit = audit

    for _ in range(2):
        await gateway.check()

    assert gateway.erases_within(30) is within_30_days
    # Once, not at every check.
    assert caplog.text.count("Users are not told when") == (0 if within_30_days else 1)


async def test_a_period_is_no_concern_while_purging_is_off(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gateway, metadata = _gateway(SANDBOX, purge_days=None)
    metadata.audit = {"state": "ok", "retention_days": 90}
    await gateway.check()
    assert "Users are not told when" not in caplog.text


async def test_the_audits_state_is_a_metric_and_logged_when_it_changes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    seen: list[str] = []
    monkeypatch.setattr(
        "wiring.mcp_gateway.metrics.set_mcp_audit_state",
        lambda state, states: seen.append(str(state)),
    )
    gateway, metadata = _gateway(SANDBOX)
    with caplog.at_level(logging.INFO):
        for audit in ("ok", "failing", "failing", None, "nonsense"):
            metadata.audit = audit and {"state": audit, "retention_days": 30}
            await gateway.check()

    assert seen == ["ok", "failing", "failing", "unknown", "unknown"]
    logged = [
        (record.levelname, record.audit_state)
        for record in caplog.records
        if hasattr(record, "audit_state")
    ]
    assert logged == [("INFO", "ok"), ("ERROR", "failing"), ("WARNING", "unknown")]


# --- What agents see ---------------------------------------------------------------


async def test_tools_of_an_unconfirmed_server_are_not_offered() -> None:
    gateway, metadata = _gateway(None)
    mcp_registry = build_mcp_registry(settings=_settings(), mcp_gateway=gateway)
    registries = create_registries(mcp_registry=mcp_registry)
    register_tools(clients=MagicMock(), registries=registries, approval_service=MagicMock())
    tools = registries.tool_registry
    names = ["email", "email_send", "slack", "slack_post", "web_research"]

    await gateway.check()
    offered = [spec.name for spec in tools.describe(names=names)]
    assert offered == ["slack", "slack_post", "web_research"]
    # Still there for a send approved earlier, which is then refused.
    assert tools.resolve(key="email_send").name == "email_send"

    metadata.answer = SANDBOX
    await gateway.check()
    assert [spec.name for spec in tools.describe(names=names)] == names


@pytest.mark.parametrize(
    ("environment", "sends"),
    [
        (EnvironmentEnum.DEVELOPMENT, True),
        (EnvironmentEnum.TESTING, True),
        (EnvironmentEnum.STAGING, False),
        (EnvironmentEnum.PRODUCTION, False),
        ("an-unknown-one", False),
    ],
)
async def test_direct_sends_only_to_listed_servers_in_development(
    environment: Any, sends: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = MagicMock()
    client.return_value.__aenter__ = AsyncMock(return_value=client)
    client.call_tool = AsyncMock()
    monkeypatch.setattr("adapters.clients.mcp.registry.MCPClientImpl", client)
    settings = _settings(enabled=False, environment=environment)
    settings.mcp_gateway = MCPGatewaySettings(MCP_DIRECT_SEND_ORIGINS="http://slack")
    registry = build_mcp_registry(settings=settings)

    async def send(server: str) -> None:
        await registry.call_tool(
            server_name=server, tool_name="send", arguments={}, approval_id="appr_1"
        )

    with pytest.raises(MCPToolCallError):
        await send("gmail")
    client.assert_not_called()
    with nullcontext() if sends else pytest.raises(MCPToolCallError):
        await send("slack")
    assert client.call_tool.await_count == int(sends)
