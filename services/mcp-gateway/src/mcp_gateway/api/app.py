"""
The gateway's ASGI application.

``POST /servers/{server}/mcp``, in this order: token, HTTP method, protocol
version, server name, access policy version, then the SDK's transport (which checks Mcp-Method and
Mcp-Name against the body and answers -32020), then the pipeline.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager, suppress
from typing import Any

import httpx2
from juris_authz import Policy, PolicyEngine, load_policy
from mcp.server.auth.middleware.bearer_auth import (
    AuthenticatedUser,
    BearerAuthBackend,
    RequireAuthMiddleware,
)
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from mcp.types import (
    HEADER_MISMATCH,
    INVALID_REQUEST,
    UNSUPPORTED_PROTOCOL_VERSION,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
)
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from mcp_gateway.api.audit import AUDIT_AUDIENCE_SUFFIX, audit_routes
from mcp_gateway.api.connections import CONNECTIONS_AUDIENCE_SUFFIX, connection_routes
from mcp_gateway.api.health import health_route
from mcp_gateway.api.metadata import metadata_route, metadata_url
from mcp_gateway.api.switches import SWITCHES_AUDIENCE_SUFFIX, switch_routes
from mcp_gateway.audit.build import build_audit
from mcp_gateway.audit.recorder import Recorder
from mcp_gateway.config import GatewaySettings
from mcp_gateway.connections.build import Builder, build_integrations
from mcp_gateway.connections.upkeep import keep_clean
from mcp_gateway.errors import (
    GatewayError,
    Outcome,
    PolicyVersionError,
    UnknownServerError,
    UpstreamUnavailableError,
)
from mcp_gateway.pipeline.authenticate import (
    JwksCache,
    JwksUnavailableError,
    JwtAuthenticator,
    policy_version_of,
    principal_from,
)
from mcp_gateway.pipeline.authorize import Authorizer, assert_registry_matches_policy
from mcp_gateway.pipeline.context import CallContext
from mcp_gateway.pipeline.proxy import Proxy
from mcp_gateway.pipeline.runner import PipelineRunner, caller_of
from mcp_gateway.registry.loader import ServerRegistry, load_registry
from mcp_gateway.sends.build import build_switches
from mcp_gateway.sends.store import ApprovalStore, keep_uses_short
from mcp_gateway.upstream.client import LiveToolCatalog, UpstreamClient
from mcp_gateway.upstream.egress import assert_egress_allowed
from mcp_gateway.vendors import INTEGRATIONS

logger = logging.getLogger(__name__)

# The only version accepted from callers. Under an older one the SDK does not
# compare Mcp-Name with the body, so a forged name would get through.
PROTOCOL_VERSION = "2026-07-28"

# On every answer given before a call reached the pipeline, whatever its body:
# always "not_sent". After that the outcome is in error.data (errors.py).
OUTCOME_HEADER = "mcp-gateway-outcome"
# With it where the refusal is ours, not the SDK's: why.
REFUSED_HEADER = "mcp-gateway-refused"

_CONTEXT_KEY = "mcp_gateway.call_context"
_IN_PIPELINE_KEY = "mcp_gateway.in_pipeline"


class McpEndpoint:
    """Everything that must pass before the SDK sees a request."""

    def __init__(
        self,
        *,
        authenticator: JwtAuthenticator,
        registry: ServerRegistry,
        sessions: StreamableHTTPSessionManager,
        public_url: AnyHttpUrl,
        policy_version: str,
        recorder: Recorder,
    ) -> None:
        self._auth_backend = BearerAuthBackend(authenticator)
        self._registry = registry
        self._sessions = sessions
        self._public_url = public_url
        self._policy_version = policy_version
        self._recorder = recorder

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        send = _marking_not_sent(scope, send)
        try:
            authenticated = await self._auth_backend.authenticate(HTTPConnection(scope))
        except JwksUnavailableError:
            response = JSONResponse(
                {"error": "temporarily_unavailable"},
                status_code=503,
                headers={"Retry-After": "5", REFUSED_HEADER: "keys_unavailable"},
            )
            await response(scope, receive, send)
            return

        if authenticated is None:
            send = _with_header(send, REFUSED_HEADER, "unauthenticated")
        else:
            scope["auth"], scope["user"] = authenticated

        server = scope["path_params"]["server"]
        require_auth = RequireAuthMiddleware(
            self._after_authentication,
            required_scopes=[],
            resource_metadata_url=metadata_url(self._public_url, server),
        )
        await require_auth(scope, receive, send)

    async def _after_authentication(self, scope: Scope, receive: Receive, send: Send) -> None:
        user = scope["user"]
        assert isinstance(user, AuthenticatedUser)
        principal = principal_from(user.access_token)
        refused: list[str] = []
        refusal = self._refusal(HTTPConnection(scope), scope, user)
        if refusal is not None:
            refused.append(refusal.headers[REFUSED_HEADER])
            await refusal(scope, receive, send)
        else:
            scope[_CONTEXT_KEY] = CallContext(
                principal=principal, server=scope["path_params"]["server"]
            )
            await self._sessions.asgi_app(scope, receive, _noting_refusal(scope, send, refused))

        if refused:
            typed = scope["path_params"]["server"]
            self._recorder.refused(
                caller_of(principal),
                server=typed if self._is_registered(typed) else None,
                typed_server=typed,
                reason=refused[0],
            )

    def _is_registered(self, server: str) -> bool:
        try:
            self._registry.server(server)
        except UnknownServerError:
            return False
        return True

    def _refusal(
        self, connection: HTTPConnection, scope: Scope, user: AuthenticatedUser
    ) -> JSONResponse | None:
        if scope["method"] != "POST":
            return _refuse(405, INVALID_REQUEST, "Only POST is supported.", "method_not_allowed")

        versions = connection.headers.getlist(MCP_PROTOCOL_VERSION_HEADER)
        if len(versions) != 1:
            return _refuse(
                400,
                HEADER_MISMATCH,
                "Send exactly one MCP-Protocol-Version header.",
                "protocol_version_missing",
            )
        if versions[0] != PROTOCOL_VERSION:
            return _refuse(
                400,
                UNSUPPORTED_PROTOCOL_VERSION,
                "Unsupported protocol version.",
                "protocol_version_unsupported",
                supported=[PROTOCOL_VERSION],
            )

        try:
            self._registry.server(scope["path_params"]["server"])
        except UnknownServerError as exc:
            return _refuse(404, exc.code, exc.message, exc.reason)

        if policy_version_of(user.access_token) != self._policy_version:
            logger.warning(
                "Refused a call decided with another access policy.",
                extra={"fields": {"expected": self._policy_version}},
            )
            mismatch = PolicyVersionError
            return _refuse(409, mismatch.code, mismatch.message, mismatch.reason)
        return None


def _refuse(status: int, code: int, message: str, reason: str, **data: Any) -> JSONResponse:
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": None,
            "error": {
                "code": code,
                "message": message,
                "data": {
                    "outcome": Outcome.NOT_SENT.value,
                    "reason": reason,
                    **data,
                },
            },
        },
        status_code=status,
        headers={REFUSED_HEADER: reason, **({"Allow": "POST"} if status == 405 else {})},
    )


def _with_header(send: Send, name: str, value: str) -> Send:
    async def sending(message: Message) -> None:
        if message["type"] == "http.response.start":
            message["headers"] = [*message.get("headers", []), (name.encode(), value.encode())]
        await send(message)

    return sending


def _marking_not_sent(scope: Scope, send: Send) -> Send:
    """
    Adds OUTCOME_HEADER to an error answer given without entering the
    pipeline: ours (401, 503, ...) and the SDK's own (-32020) alike.
    """

    marked = _with_header(send, OUTCOME_HEADER, Outcome.NOT_SENT.value)

    async def sending(message: Message) -> None:
        refused = message["type"] == "http.response.start" and message["status"] >= 400
        await (marked if refused and not scope.get(_IN_PIPELINE_KEY) else send)(message)

    return sending


def _noting_refusal(scope: Scope, send: Send, refused: list[str]) -> Send:
    """Notes an error answer of the SDK's own, given before the pipeline."""

    async def sending(message: Message) -> None:
        if (
            message["type"] == "http.response.start"
            and message["status"] >= 400
            and not scope.get(_IN_PIPELINE_KEY)
        ):
            refused.append("protocol_error")
        await send(message)

    return sending


def _mcp_server(runner: PipelineRunner) -> Server[Any]:
    def call_context(ctx: ServerRequestContext[Any, Any]) -> CallContext:
        assert ctx.request is not None  # always set by the HTTP transport
        ctx.request.scope[_IN_PIPELINE_KEY] = True
        context = ctx.request.scope[_CONTEXT_KEY]
        assert isinstance(context, CallContext)
        return context

    async def list_tools(
        ctx: ServerRequestContext[Any, Any], _: PaginatedRequestParams | None
    ) -> ListToolsResult:
        context = call_context(ctx)
        try:
            return await runner.list_tools(principal=context.principal, server=context.server)
        except GatewayError as exc:
            raise exc.to_mcp_error() from None

    async def call_tool(
        ctx: ServerRequestContext[Any, Any], params: CallToolRequestParams
    ) -> CallToolResult:
        context = call_context(ctx)
        try:
            return await runner.call_tool(
                principal=context.principal,
                server=context.server,
                tool=params.name,
                arguments=params.arguments or {},
            )
        except GatewayError as exc:
            raise exc.to_mcp_error() from None

    return Server("juris-mcp-gateway", on_list_tools=list_tools, on_call_tool=call_tool)


def create_app(
    settings: GatewaySettings,
    *,
    policy: Policy | None = None,
    builders: Mapping[str, Builder] = INTEGRATIONS,
) -> Starlette:
    """
    Composition root: builds every part from the settings. ``policy`` and
    ``builders`` are for tests; they are otherwise the policy in packages/authz
    and the integrations in vendors/.
    """

    engine = PolicyEngine(policy or load_policy())
    registry = load_registry(settings.REGISTRY_PATH).with_urls(settings.UPSTREAM_URLS)
    assert_registry_matches_policy(registry=registry, engine=engine)
    for name in settings.ENABLED_SERVERS:
        registry.server(name)  # raises for a name that isn't registered
    for server in registry.servers():
        # A server that could never be called is a configuration mistake. One
        # of an integration is checked when it is enabled.
        if server.integration is None:
            assert_egress_allowed(server.url, allowed=settings.EGRESS_ALLOWLIST)

    audit = build_audit(settings)
    recorder = audit.recorder
    approvals = ApprovalStore(
        engine=audit.writer_engine,
        timeout_s=settings.AUDIT_SAVE_TIMEOUT_S,
        block_writes=settings.BLOCK_WRITES,
    )
    upstream = UpstreamClient(
        allowed_origins=settings.EGRESS_ALLOWLIST,
        connect_timeout_s=settings.UPSTREAM_CONNECT_TIMEOUT_S,
    )
    catalog = LiveToolCatalog(
        client=upstream,
        ttl_s=settings.TOOL_CACHE_TTL_S,
        failure_ttl_s=settings.TOOL_CACHE_FAILURE_TTL_S,
    )
    integrations = build_integrations(
        settings,
        builders=builders,
        registry=registry,
        operator=audit.operator_engine,
        writer=audit.writer_engine,
        approvals=approvals,
    )
    runner = PipelineRunner(
        registry=registry,
        authorizer=Authorizer(
            environment=settings.ENVIRONMENT,
            engine=engine,
            enabled_servers=settings.ENABLED_SERVERS,
        ),
        proxy=Proxy(
            client=upstream,
            catalog=catalog,
            call_timeout_s=settings.UPSTREAM_CALL_TIMEOUT_S,
            read_retries=settings.UPSTREAM_READ_RETRIES,
        ),
        recorder=recorder,
        approvals=approvals,
        integrations=integrations,
    )
    sessions = StreamableHTTPSessionManager(
        _mcp_server(runner),
        json_response=True,
        stateless=True,
        # Guards cookie-less local servers against browsers; every request
        # here needs a bearer token.
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    jwks_client = httpx2.AsyncClient(
        timeout=settings.JWKS_TIMEOUT_S, follow_redirects=False, trust_env=False
    )
    signing_keys = JwksCache(
        url=str(settings.JWKS_URL),
        http_client=jwks_client,
        ttl_s=settings.JWKS_TTL_S,
        max_stale_s=settings.JWKS_MAX_STALE_S,
        min_refetch_s=settings.JWKS_MIN_REFETCH_S,
    )

    def for_people(audience_suffix: str) -> JwtAuthenticator:
        return JwtAuthenticator(
            keys=signing_keys,
            issuer=settings.ISSUER,
            audience=f"{settings.AUDIENCE}{audience_suffix}",
            names_agent=False,
        )

    endpoint = McpEndpoint(
        authenticator=JwtAuthenticator(
            keys=signing_keys,
            issuer=settings.ISSUER,
            audience=settings.AUDIENCE,
        ),
        registry=registry,
        sessions=sessions,
        public_url=settings.PUBLIC_URL,
        policy_version=engine.policy.version,
        recorder=recorder,
    )

    if settings.BLOCK_WRITES:
        logger.warning("MCP_GATEWAY_BLOCK_WRITES is on: every write is refused.")

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        for server in registry.servers():
            if server.integration is not None:
                continue
            try:
                verified = await catalog.verified_tools(server)
                fields: dict[str, Any] = {"available": True, "verified_tools": sorted(verified)}
            except UpstreamUnavailableError:
                fields = {"available": False}
            logger.info(
                "mcp_server_registered",
                extra={"fields": {"server": server.name, "sandbox": server.sandbox, **fields}},
            )
        loops = [
            asyncio.create_task(recorder.run(interval_s=settings.AUDIT_REPLAY_INTERVAL_S)),
            asyncio.create_task(audit.eraser.run(interval_s=settings.AUDIT_ERASE_INTERVAL_S)),
            asyncio.create_task(
                keep_uses_short(audit.operator_engine, interval_s=settings.AUDIT_ERASE_INTERVAL_S)
            ),
            # Also while no integration is enabled: what one left must go all the same.
            asyncio.create_task(
                keep_clean(audit.operator_engine, interval_s=settings.AUDIT_ERASE_INTERVAL_S)
            ),
        ]
        try:
            async with jwks_client, sessions.run():
                yield
        finally:
            for loop in loops:
                loop.cancel()
                with suppress(asyncio.CancelledError):
                    await loop
            await approvals.close()
            await recorder.close()
            await audit.operator_engine.dispose()

    return Starlette(
        routes=[
            health_route(
                registry=registry,
                catalog=catalog,
                recorder=recorder,
                eraser=audit.eraser,
                block_writes=settings.BLOCK_WRITES,
                integrations=integrations,
                operator=audit.operator_engine,
            ),
            metadata_route(
                registry=registry,
                public_url=settings.PUBLIC_URL,
                policy_version=engine.policy.version,
            ),
            *audit_routes(
                reader=audit.reader,
                engine=engine,
                authenticator=for_people(AUDIT_AUDIENCE_SUFFIX),
            ),
            *switch_routes(
                switches=build_switches(settings, engine=audit.operator_engine, registry=registry),
                engine=engine,
                authenticator=for_people(SWITCHES_AUDIENCE_SUFFIX),
            ),
            *connection_routes(
                integrations=integrations,
                runner=runner,
                engine=engine,
                authenticator=for_people(CONNECTIONS_AUDIENCE_SUFFIX),
            ),
            Route("/servers/{server}/mcp", endpoint),
        ],
        lifespan=lifespan,
    )
