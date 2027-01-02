"""
Real servers on real sockets for the tests: a JWKS endpoint, an MCP server
that records what reaches it, and the gateway between them.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx2
import jwt
import uvicorn
import yaml
from audit_database import PostgresServer
from cryptography.hazmat.primitives.asymmetric import ec
from juris_authz import Policy
from juris_crypto import (
    GENESIS,
    Sealed,
    WrappedKey,
    arguments_hash,
    chain_mac,
    new_key_line,
    parse_keyring,
    unseal,
)
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from mcp_gateway.api.app import create_app
from mcp_gateway.audit.records import Event, Kind, chained_fields
from mcp_gateway.config import GatewaySettings
from mcp_gateway.registry.schema_hash import tool_schema_hash

PROTOCOL = "2026-07-28"
ISSUER = "juris-api"
AUDIENCE = "mcp-gateway"

# The access policy for the servers write_registry() writes. A reader may only
# look things up; "contract" has no tool; sending depends on a flag that only
# the API can check.
POLICY = Policy.model_validate(
    {
        "schema_version": 1,
        "roles": ["reader", "member", "admin"],
        "agents": ["legal", "contract"],
        "actions": ["read", "send", "read_audit", "manage_sends"],
        "attributes": {"messaging_tools": {"api_only": True}},
        "tools": {
            "lookup": {"action": "read", "mcp": [{"server": "test-server", "tool": "lookup"}]},
            "send": {"action": "send", "mcp": [{"server": "test-server", "tool": "send"}]},
        },
        "rules": [
            {"id": "read", "effect": "allow", "roles": ["reader", "member"], "actions": ["read"]},
            {"id": "send", "effect": "allow", "roles": ["member"], "actions": ["send"]},
            {"id": "audit", "effect": "allow", "roles": ["admin"], "actions": ["read_audit"]},
            {"id": "sends", "effect": "allow", "roles": ["admin"], "actions": ["manage_sends"]},
            {"id": "legal-lookup", "effect": "allow", "agents": ["legal"], "tools": ["lookup"]},
            {
                "id": "legal-send",
                "effect": "allow",
                "agents": ["legal"],
                "tools": ["send"],
                "when": {"messaging_tools": True},
            },
        ],
    }
)


# --- The audit --------------------------------------------------------------


@dataclass
class AuditDatabase:
    """A database of one test's own, and the keys to go with it."""

    server: PostgresServer
    name: str
    content_keys: str = field(default_factory=lambda: new_key_line("content-1"))
    index_keys: str = field(default_factory=lambda: new_key_line("index-1"))
    chain_keys: str = field(default_factory=lambda: new_key_line("chain-1"))

    def url(self, role: str = "mcp_gateway_writer") -> str:
        return self.server.url(self.name, role)

    def settings(self, directory: Path) -> dict[str, Any]:
        """The gateway's settings, with every secret in a file as in production."""

        secrets = {
            "AUDIT_DATABASE_URL": self.url(),
            "AUDIT_OPERATOR_DATABASE_URL": self.url("mcp_gateway_operator"),
            "AUDIT_CONTENT_KEYS": self.content_keys,
            "AUDIT_INDEX_KEYS": self.index_keys,
            "AUDIT_CHAIN_KEYS": self.chain_keys,
        }
        folder = directory / "secrets"
        folder.mkdir(exist_ok=True)
        for name, text in secrets.items():
            (folder / name).write_text(f"{text}\n")
        return {
            **{f"{name}_FILE": folder / name for name in secrets},
            "AUDIT_OUTBOX_DIR": directory / "outbox",
            "AUDIT_REPLAY_INTERVAL_S": 0.1,
        }

    def rows(self, query: str) -> list[dict[str, Any]]:
        """As the server's superuser. ``{s}`` is the schema."""

        wrapped = f"SELECT json_agg(row_to_json(q)) FROM ({query}) q"
        text = self.server.sql(wrapped.replace("{s}", "mcp_gateway"), database=self.name)
        found: list[dict[str, Any]] = json.loads(text) if text else []
        return found

    def records(self) -> list[dict[str, Any]]:
        return self.rows("SELECT * FROM {s}.audit_records ORDER BY sequence")

    def open(self, row: dict[str, Any]) -> dict[str, Any]:
        """A record's content, decrypted with this database's keys."""

        (key,) = self.rows(f"SELECT * FROM {{s}}.audit_record_keys WHERE record_id = '{row['id']}'")
        content: dict[str, Any] = json.loads(
            unseal(
                Sealed(
                    ciphertext=_bytes(row["ciphertext"]),
                    version=row["content_version"],
                    key=WrappedKey(key["key_id"], _bytes(key["wrapped_key"])),
                ),
                record_id=row["id"],
                context=_event(row).context(),
                kek=parse_keyring(self.content_keys, purpose="content"),
            )
        )
        return content

    def broken_at(self) -> int | None:
        """The first record that doesn't fit the chain."""

        ring = parse_keyring(self.chain_keys, purpose="chain")
        previous = GENESIS
        for position, row in enumerate(self.records(), start=1):
            ciphertext = row["ciphertext"]
            mac = chain_mac(
                ring,
                key_id=row["chain_key_id"],
                sequence=position,
                previous=previous,
                fields=chained_fields(
                    event=_event(row),
                    recorded_at=datetime.fromisoformat(row["recorded_at"]),
                    content_dropped=row["content_dropped"],
                    content_version=row["content_version"],
                    ciphertext=_bytes(ciphertext) if ciphertext is not None else None,
                ),
            )
            if mac != _bytes(row["mac"]):
                return position
            previous = mac
        return None


def _bytes(text: str) -> bytes:
    return bytes.fromhex(text.removeprefix("\\x"))


def _event(row: dict[str, Any]) -> Event:
    values = {item.name: row[item.name] for item in fields(Event)}
    for name in ("occurred_at", "received_at"):
        values[name] = datetime.fromisoformat(values[name])
    return Event(**{**values, "kind": Kind(row["kind"])})


# The current test's (conftest.py).
_audit: AuditDatabase | None = None


def use_audit_database(database: AuditDatabase | None) -> None:
    global _audit
    _audit = database


def audit_settings(directory: Path) -> dict[str, Any]:
    assert _audit is not None
    return _audit.settings(directory)


@asynccontextmanager
async def serve(app: Any) -> AsyncIterator[str]:
    """Run an ASGI app on a free local port; yields its origin."""

    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            task.result()
            raise RuntimeError("server did not start")
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


# --- Tokens -----------------------------------------------------------------


def approval_of(arguments: dict[str, Any], **changes: str) -> dict[str, str]:
    """A new approval of ``send`` with these arguments, as juris-api signs it."""

    return {
        "id": f"appr_{uuid.uuid4().hex}",
        "server": "test-server",
        "tool": "send",
        "arguments_hash": arguments_hash(arguments),
        **changes,
    }


@dataclass
class Signer:
    kid: str = field(default_factory=lambda: uuid.uuid4().hex)
    key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )

    def jwk(self) -> dict[str, Any]:
        public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key()))
        return {**public, "kid": self.kid, "use": "sig", "alg": "ES256"}

    def claims(self, **changes: Any) -> dict[str, Any]:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "user-1",
            "role": "member",
            "agent": "legal",
            "policy_version": POLICY.version,
            # For the call most tests make.
            "approval": approval_of({"text": "hello"}),
            "jti": uuid.uuid4().hex,
            "iat": now,
            "exp": now + 60,
            **changes,
        }
        return {name: value for name, value in claims.items() if value is not None}

    def token(self, *, headers: dict[str, Any] | None = None, **changes: Any) -> str:
        return jwt.encode(
            self.claims(**changes),
            self.key,
            algorithm="ES256",
            headers={"kid": self.kid, **(headers or {})},
        )


@dataclass
class JwksServer:
    signers: list[Signer]
    up: bool = True
    fetches: int = 0

    def app(self) -> Starlette:
        async def jwks(_: Request) -> JSONResponse:
            self.fetches += 1
            if not self.up:
                return JSONResponse({}, status_code=500)
            return JSONResponse({"keys": [signer.jwk() for signer in self.signers]})

        return Starlette(routes=[Route("/jwks.json", jwks)])


# --- An MCP server behind the gateway ---------------------------------------

_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
}


def _tool(name: str) -> Tool:
    return Tool(name=name, description=f"The {name} tool.", input_schema=_SCHEMA)


@dataclass
class Upstream:
    """
    ``lookup`` is registered as a read, ``send`` as a write, ``unlisted`` is
    offered but not registered.
    """

    tools: dict[str, Tool] = field(
        default_factory=lambda: {name: _tool(name) for name in ("lookup", "send", "unlisted")}
    )
    # Seconds each successive call sleeps before answering; then none.
    delays: list[float] = field(default_factory=list)
    # Run the call, then answer with this instead of the result.
    answer_with: Response | None = None
    # Run the call, then return a result with isError set.
    tool_error: bool = False
    # Answer a call with this JSON-RPC error, without running it.
    refuse_calls_with: int | None = None
    # Behave like a server that predates 2026-07-28.
    legacy: bool = False
    redirect_to: str | None = None
    up: bool = True
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    bodies: list[bytes] = field(default_factory=list)

    def app(self) -> Starlette:
        async def list_tools(_: Any, __: Any) -> ListToolsResult:
            return ListToolsResult(tools=list(self.tools.values()))

        async def call_tool(_: Any, params: Any) -> CallToolResult:
            if self.refuse_calls_with is not None:
                raise MCPError(code=self.refuse_calls_with, message="refused")
            self.calls.append((params.name, params.arguments))
            if self.delays:
                await asyncio.sleep(self.delays.pop(0))
            text = f"{params.name}: {params.arguments['text']}"
            return CallToolResult(
                content=[TextContent(type="text", text=text)], is_error=self.tool_error
            )

        sessions = StreamableHTTPSessionManager(
            Server("upstream", on_list_tools=list_tools, on_call_tool=call_tool),
            json_response=True,
            stateless=True,
            security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

        upstream = self

        class Endpoint:
            async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
                await upstream._handle(sessions, scope, receive, send)

        @asynccontextmanager
        async def lifespan(_: Starlette) -> AsyncIterator[None]:
            async with sessions.run():
                yield

        return Starlette(routes=[Route("/mcp", Endpoint())], lifespan=lifespan)

    async def _handle(
        self, sessions: StreamableHTTPSessionManager, scope: Scope, receive: Receive, send: Send
    ) -> None:
        request = Request(scope, receive)
        body = await request.body()
        self.headers.append(dict(request.headers))
        self.bodies.append(body)

        refusal: Response | None = None
        if not self.up:
            refusal = Response(status_code=503)
        elif self.redirect_to is not None:
            refusal = RedirectResponse(self.redirect_to, status_code=307)
        elif self.legacy and request.headers.get("mcp-protocol-version") == PROTOCOL:
            refusal = JSONResponse({"error": "Unsupported protocol version"}, status_code=400)
        if refusal is not None:
            await refusal(scope, receive, send)
            return

        delivered = False

        async def replay() -> Any:
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}

        if self.answer_with is not None and b'"tools/call"' in body:

            async def swallow(_: Any) -> None:
                return None

            await sessions.asgi_app(scope, replay, swallow)
            await self.answer_with(scope, receive, send)
            return

        await sessions.asgi_app(scope, replay, send)


# --- The gateway ------------------------------------------------------------


@dataclass
class Gateway:
    origin: str
    signer: Signer
    jwks: JwksServer
    upstream: Upstream

    def url(self, server: str = "test-server") -> str:
        return f"{self.origin}/servers/{server}/mcp"

    @asynccontextmanager
    async def client(self, server: str = "test-server", **claims: Any) -> AsyncIterator[Client]:
        headers = {"Authorization": f"Bearer {self.signer.token(**claims)}"}
        async with (
            httpx2.AsyncClient(headers=headers, timeout=10) as http_client,
            Client(
                streamable_http_client(self.url(server), http_client=http_client),
                mode=PROTOCOL,
                cache=None,
            ) as client,
        ):
            yield client

    async def post(
        self,
        *,
        token: str | None = None,
        server: str = "test-server",
        method: str = "tools/call",
        tool: str = "send",
        headers: dict[str, str | None] | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> httpx2.Response:
        """A hand-made request, for what a correct client never sends."""

        params: dict[str, Any] = {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": PROTOCOL,
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": {},
            }
        }
        if method == "tools/call":
            params |= {"name": tool, "arguments": arguments or {"text": "hello"}}
        merged: dict[str, str | None] = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
            "Mcp-Method": method,
            "Mcp-Name": tool if method == "tools/call" else None,
            "Authorization": f"Bearer {token}" if token is not None else None,
            **(headers or {}),
        }
        async with httpx2.AsyncClient(timeout=10) as client:
            return await client.post(
                self.url(server),
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                headers={name: value for name, value in merged.items() if value is not None},
            )


def write_registry(path: Path, upstream: Upstream, url: str, *, sandbox: bool = True) -> Path:
    path.write_text(
        yaml.safe_dump(
            {
                "servers": [
                    {
                        "name": "test-server",
                        "url": url,
                        "sandbox": sandbox,
                        "internal": True,
                        "tools": [
                            {
                                "name": name,
                                "access": access,
                                "sha256": tool_schema_hash(upstream.tools[name]),
                                "recipients": ["text"] if name == "send" else [],
                            }
                            for name, access in (("lookup", "read"), ("send", "write"))
                        ],
                    }
                ]
            }
        )
    )
    return path


@asynccontextmanager
async def running_gateway(
    tmp_path: Path,
    *,
    upstream: Upstream | None = None,
    sandbox: bool = True,
    **settings: Any,
) -> AsyncIterator[Gateway]:
    upstream = upstream or Upstream()
    signer = Signer()
    jwks = JwksServer(signers=[signer])

    async with serve(jwks.app()) as jwks_origin, serve(upstream.app()) as upstream_origin:
        registry = write_registry(
            tmp_path / "servers.yaml", upstream, f"{upstream_origin}/mcp", sandbox=sandbox
        )
        app = create_app(
            GatewaySettings(
                **{
                    "ENVIRONMENT": "testing",
                    "JWKS_URL": f"{jwks_origin}/jwks.json",
                    "REGISTRY_PATH": registry,
                    "EGRESS_ALLOWLIST": upstream_origin,
                    "PUBLIC_URL": "https://gateway.example",
                    "UPSTREAM_CONNECT_TIMEOUT_S": 2,
                    "UPSTREAM_CALL_TIMEOUT_S": 2,
                    **audit_settings(tmp_path),
                    **settings,
                }
            ),
            policy=POLICY,
        )
        async with serve(app) as origin:
            yield Gateway(origin=origin, signer=signer, jwks=jwks, upstream=upstream)
