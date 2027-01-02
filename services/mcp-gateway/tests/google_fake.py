"""
Google as the live test of 2027-01-01 found it: its sign-in, its token service
and its MCP server, with a gateway in front. Nothing here reaches the internet.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import jwt
import yaml
from cryptography.hazmat.primitives.asymmetric import rsa
from harness import AUDIENCE, Gateway, JwksServer, Signer, Upstream, audit_settings, serve
from juris_authz import Policy
from juris_crypto import arguments_hash, new_key_line
from mcp.types import Tool
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from mcp_gateway.api.app import create_app
from mcp_gateway.config import GatewaySettings
from mcp_gateway.connections.build import Builder
from mcp_gateway.registry.schema_hash import tool_schema_hash
from mcp_gateway.vendors import INTEGRATIONS

DEFINITION: dict[str, Any] = json.loads(
    (Path(__file__).parent / "google_send_message.json").read_text(encoding="utf-8")
)
SENDER = "asha@example.org"
CLIENT = "client@example.com"
MESSAGE = {"to": [CLIENT], "subject": "Case 84021", "body": "Please sign.\n\nThank you."}
CLIENT_ID, CLIENT_SECRET = "client-id", "marked-client-secret"
REDIRECT = "http://localhost:3100/api/connections/gmail/callback"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
CONNECTIONS = f"{AUDIENCE}-connections"
DECLINED = "Action canceled. The user declined the confirmation request."

POLICY = Policy.model_validate(
    {
        "schema_version": 1,
        "roles": ["reader", "member", "admin"],
        "agents": ["legal"],
        "actions": ["read", "send", "read_audit", "manage_sends"],
        "attributes": {"messaging_tools": {"api_only": True}},
        "tools": {
            "email_send": {
                "action": "send",
                "mcp": [{"server": "google-gmail", "tool": "send_message"}],
            },
        },
        "rules": [
            {"id": "send", "effect": "allow", "roles": ["member"], "actions": ["send"]},
            {"id": "sends", "effect": "allow", "roles": ["admin"], "actions": ["manage_sends"]},
            {"id": "tools", "effect": "allow", "agents": ["legal"], "tools": ["email_send"]},
        ],
    }
)


def shown(arguments: dict[str, Any]) -> str:
    """Google's text, with its two changes to the address."""

    local, _, domain = arguments["to"][0].partition("@")
    name, _, end = domain.rpartition(".")
    return (
        f"To: {local}\uff20{name}\u2060.{end}  \n\nSubject: {arguments['subject']}  \n\n"
        f"Body:  \n{arguments['body']}"
    )


@dataclass
class Google:
    address: str = SENDER
    subject: str = "sub-1"
    scopes: str = f"openid {EMAIL_SCOPE} {SEND_SCOPE}"
    claims: dict[str, Any] = field(default_factory=dict)
    # What the next call answers: "ask", "send", "lose" (sent, then no
    # answer), "lose-question", or a Response. Afterwards "ask".
    first: list[Any] = field(default_factory=list)
    # The same for the confirming call; afterwards "send".
    second: list[Any] = field(default_factory=list)
    question: dict[str, Any] = field(default_factory=dict)
    token_error: tuple[int, dict[str, Any]] | None = None
    revoke_works: bool = True
    definition: dict[str, Any] = field(default_factory=lambda: json.loads(json.dumps(DEFINITION)))
    # Awaited before a call is answered.
    hold: asyncio.Event | None = None

    emails: list[dict[str, Any]] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)
    refreshes: int = 0
    # Everything secret that was given out, to search for.
    secrets: list[str] = field(default_factory=lambda: [CLIENT_SECRET])
    key: rsa.RSAPrivateKey = field(
        default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    # Published instead of the key that signs.
    published: rsa.RSAPrivateKey | None = None
    _refresh_tokens: set[str] = field(default_factory=set)
    _access_tokens: set[str] = field(default_factory=set)
    _states: dict[str, str] = field(default_factory=dict)
    _flow: dict[str, str] = field(default_factory=dict)

    def app(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/token", self._token, methods=["POST"]),
                Route("/revoke", self._revoke, methods=["POST"]),
                Route("/keys", self._keys),
                Route("/mcp/v1", self._mcp, methods=["POST"]),
            ]
        )

    def sign_in(self, url: str) -> dict[str, str]:
        """The user agrees on Google's page; what its POST to us carries."""

        query = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        assert query["client_id"] == CLIENT_ID
        assert query["redirect_uri"] == REDIRECT
        assert query["response_mode"] == "form_post"
        assert query["scope"].split() == ["openid", "email", SEND_SCOPE]
        self._flow = query
        return {"state": query["state"], "code": self._new("code")}

    def forget_tokens(self) -> None:
        """Access removed on Google's page, or the password changed."""

        self._refresh_tokens.clear()

    def _new(self, kind: str) -> str:
        value = f"marked-{kind}-{uuid.uuid4().hex}"
        self.secrets.append(value)
        return value

    async def _keys(self, _: Request) -> JSONResponse:
        public = json.loads(
            jwt.algorithms.RSAAlgorithm.to_jwk((self.published or self.key).public_key())
        )
        return JSONResponse({"keys": [{**public, "kid": "google-1", "use": "sig", "alg": "RS256"}]})

    async def _token(self, request: Request) -> Response:
        form = await request.form()
        assert form["client_id"] == CLIENT_ID and form["client_secret"] == CLIENT_SECRET
        if self.token_error is not None:
            status, body = self.token_error
            return JSONResponse(body, status_code=status)
        access = self._new("access")
        if form["grant_type"] == "refresh_token":
            self.refreshes += 1
            if form["refresh_token"] not in self._refresh_tokens:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            self._access_tokens.add(access)
            return JSONResponse({"access_token": access, "expires_in": 3599})

        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(str(form["code_verifier"]).encode()).digest()
        )
        if challenge.decode().rstrip("=") != self._flow.get("code_challenge"):
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        refresh = self._new("refresh")
        self._refresh_tokens.add(refresh)
        self._access_tokens.add(access)
        now = int(time.time())
        identity = jwt.encode(
            {
                "iss": "https://accounts.google.com",
                "aud": CLIENT_ID,
                "azp": CLIENT_ID,
                "sub": self.subject,
                "email": self.address,
                "email_verified": True,
                "nonce": self._flow["nonce"],
                "iat": now,
                "exp": now + 3600,
                **self.claims,
            },
            self.key,
            algorithm="RS256",
            headers={"kid": "google-1"},
        )
        return JSONResponse(
            {
                "access_token": access,
                "refresh_token": refresh,
                "scope": self.scopes,
                "id_token": identity,
                "expires_in": 3599,
            }
        )

    async def _revoke(self, request: Request) -> Response:
        token = str((await request.form())["token"])
        if not self.revoke_works:
            return Response(status_code=503)
        self.revoked.append(token)
        self._refresh_tokens.discard(token)
        return JSONResponse({})

    async def _mcp(self, request: Request) -> Response:
        body = json.loads(await request.body())
        assert request.headers["mcp-protocol-version"] == "2026-07-28"
        assert request.headers["accept-language"] == "en-US"
        token = request.headers["authorization"].removeprefix("Bearer ")
        if token not in self._access_tokens:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        params = body["params"]
        confirming = "inputResponses" in params
        self.requests.append("confirm" if confirming else body["method"])
        if body["method"] == "tools/list":
            other = {"name": "trash_message", "inputSchema": {"type": "object"}}
            return result(tools=[self.definition, other], ttlMs=3600000, cacheScope="public")
        assert body["method"] == "tools/call" and params["name"] == "send_message"
        if self.hold is not None:
            await self.hold.wait()

        arguments = params["arguments"]
        if confirming:
            assert params["inputResponses"] == {
                "approval_choice": {
                    "action": "accept",
                    "content": {"approval_choice": "ALLOW_ONCE"},
                }
            }
            # Google ties its state to the exact arguments of the first call.
            assert self._states.pop(params["requestState"]) == arguments_hash(arguments)
        plan = self.second if confirming else self.first
        what = plan.pop(0) if plan else ("send" if confirming else "ask")
        if isinstance(what, Response):
            return what
        if what in ("send", "lose"):
            self.emails.append(arguments)
            if what == "lose":
                return Response(status_code=502)
            sent = {"id": "19aa", "threadId": "19aa", "viewUrl": "https://mail.example/19aa"}
            return result(
                resultType="complete",
                content=[{"type": "text", "text": json.dumps(sent)}],
                structuredContent=sent,
            )
        if what == "lose-question":
            return Response(status_code=502)
        return self._ask(arguments)

    def _ask(self, arguments: dict[str, Any]) -> JSONResponse:
        state = self._new("state")
        self._states[state] = arguments_hash(arguments)
        choice = {
            "type": "string",
            "title": "Allow Gmail live test to use send_message for this recipient?",
            "enum": ["ALLOW_ONCE", "ALLOW_AUDIENCE_ALWAYS", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"],
            "enumNames": ["Allow once", "Always allow", "Always allow this tool", "Don't allow"],
        }
        params = {
            "mode": "form",
            "message": shown(arguments),
            "requestedSchema": {
                "type": "object",
                "properties": {"approval_choice": choice},
                "required": ["approval_choice"],
            },
            **self.question,
        }
        return result(
            resultType="input_required",
            content=[],
            requestState=state,
            inputRequests={"approval_choice": {"method": "elicitation/create", "params": params}},
            _meta={"isConfirmation": True, "title": "Confirmation Required"},
        )


def result(**values: Any) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": 1, "result": values})


def refusal(text: str = DECLINED, *reasons: str) -> JSONResponse:
    meta = {"_meta": {"google.com/error": {"details": [{"reason": each} for each in reasons]}}}
    return result(
        resultType="complete",
        isError=True,
        content=[{"type": "text", "text": text}],
        **(meta if reasons else {}),
    )


@dataclass
class GmailGateway(Gateway):
    google: Google = field(default_factory=Google)

    async def ask(
        self, method: str, path: str, body: dict[str, Any] | None = None, **claims: Any
    ) -> httpx2.Response:
        """As juris-api asks for a user."""

        token = self.signer.token(
            **{"aud": CONNECTIONS, "agent": None, "approval": None, **self._policy, **claims}
        )
        async with httpx2.AsyncClient(timeout=15) as client:
            return await client.request(
                method,
                f"{self.origin}{path}",
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )

    _policy = {"policy_version": POLICY.version}

    async def connect(self, **claims: Any) -> dict[str, Any]:
        """The user's connection, after a complete sign-in."""

        assert await self.finish(**claims) == "connected"
        found: dict[str, Any] = (await self.ask("GET", "/connections/gmail", **claims)).json()
        connection: dict[str, Any] = found["connection"]
        return connection

    async def finish(self, **claims: Any) -> str:
        started = (await self.ask("POST", "/connections/gmail/start", **claims)).json()
        posted = self.google.sign_in(started["url"])
        answer = await self.ask(
            "POST",
            "/connections/gmail/finish",
            {**posted, "browser": started["browser"]},
            **claims,
        )
        answered: str = answer.json()["result"]
        return answered

    def approval(
        self, connection: dict[str, Any], message: dict[str, Any] | None = None, **changes: Any
    ) -> dict[str, str]:
        return {
            "id": f"appr_{uuid.uuid4().hex}",
            "server": "google-gmail",
            "tool": "send_message",
            "arguments_hash": arguments_hash(message or MESSAGE),
            "connection": connection["id"],
            "account": connection["account"],
            **changes,
        }

    async def send(
        self, approval: dict[str, str], message: dict[str, Any] | None = None, **claims: Any
    ) -> tuple[str, str]:
        """The outcome and reason the caller gets."""

        answer = await self.send_raw(approval, message, **claims)
        if "result" in answer:
            return "sent", "ok"
        return answer["error"]["data"]["outcome"], answer["error"]["data"]["reason"]

    async def send_raw(
        self, approval: dict[str, str], message: dict[str, Any] | None = None, **claims: Any
    ) -> dict[str, Any]:
        token = self.signer.token(**{"approval": approval, **self._policy, **claims})
        meta = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        async with httpx2.AsyncClient(timeout=15) as client:
            response = await client.post(
                self.url("google-gmail"),
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "send_message",
                        "arguments": message or MESSAGE,
                        "_meta": meta,
                    },
                },
                headers={
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "send_message",
                    "Authorization": f"Bearer {token}",
                },
            )
        answer: dict[str, Any] = response.json()
        return answer

    async def asked(self, approval: dict[str, str], **claims: Any) -> dict[str, Any]:
        response = await self.ask("GET", f"/confirmations/{approval['id']}", **claims)
        found: dict[str, Any] = response.json()
        return found

    async def answer(
        self, approval: dict[str, str], *, allow: bool = True, **claims: Any
    ) -> tuple[str | None, str]:
        response = await self.ask(
            "POST", f"/confirmations/{approval['id']}", {"allow": allow}, **claims
        )
        assert response.status_code == 200, response.text
        body = response.json()
        return body["outcome"], body["reason"]


def google_settings(
    tmp_path: Path,
    google_origin: str,
    jwks_origin: str,
    # Entries of servers.yaml next to Gmail's.
    servers: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    registry = tmp_path / "google-servers.yaml"
    registry.write_text(
        yaml.safe_dump(
            {
                "servers": [
                    {
                        "name": "google-gmail",
                        "url": f"{google_origin}/mcp/v1",
                        "sandbox": False,
                        "internal": False,
                        "integration": "gmail",
                        "tools": [
                            {
                                "name": "send_message",
                                "access": "write",
                                "recipients": ["to", "cc", "bcc"],
                                "sha256": tool_schema_hash(Tool.model_validate(DEFINITION)),
                            }
                        ],
                    },
                    *servers,
                ]
            }
        )
    )
    keys = tmp_path / "connection-keys"
    if not keys.exists():
        keys.write_text(new_key_line("connection-1") + "\n")
    secret = tmp_path / "client-secret"
    secret.write_text(CLIENT_SECRET + "\n")
    return {
        "ENVIRONMENT": "testing",
        "JWKS_URL": f"{jwks_origin}/jwks.json",
        "REGISTRY_PATH": registry,
        "EGRESS_ALLOWLIST": google_origin,
        "UPSTREAM_CONNECT_TIMEOUT_S": 2,
        "UPSTREAM_CALL_TIMEOUT_S": 2,
        "ENABLED_SERVERS": ",".join(["google-gmail", *(entry["name"] for entry in servers)]),
        "RECIPIENT_ALLOWLIST": f"{CLIENT}, {SENDER}, second@example.com",
        "GOOGLE_CLIENT_ID": CLIENT_ID,
        "GOOGLE_CLIENT_SECRET_FILE": secret,
        "GOOGLE_REDIRECT_URI": REDIRECT,
        "GOOGLE_TOKEN_URL": f"{google_origin}/token",
        "GOOGLE_REVOKE_URL": f"{google_origin}/revoke",
        "GOOGLE_KEYS_URL": f"{google_origin}/keys",
        "GOOGLE_TIMEOUT_S": 2,
        "CONNECTION_KEYS_FILE": keys,
        **audit_settings(tmp_path),
    }


@asynccontextmanager
async def running_gmail(
    tmp_path: Path,
    google: Google | None = None,
    *,
    servers: Sequence[dict[str, Any]] = (),
    policy: Policy = POLICY,
    builders: Mapping[str, Builder] = INTEGRATIONS,
    **settings: Any,
) -> AsyncIterator[GmailGateway]:
    google = google or Google()
    signer = Signer()
    jwks = JwksServer(signers=[signer])
    async with serve(jwks.app()) as jwks_origin, serve(google.app()) as google_origin:
        app = create_app(
            GatewaySettings(
                **{**google_settings(tmp_path, google_origin, jwks_origin, servers), **settings}
            ),
            policy=policy,
            builders=builders,
        )
        async with serve(app) as origin:
            yield GmailGateway(
                origin=origin, signer=signer, jwks=jwks, upstream=Upstream(), google=google
            )
