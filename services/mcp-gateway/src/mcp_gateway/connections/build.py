"""Builds the integrations whose server is enabled."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx2
from juris_crypto import KeyRing
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.keys import load_audit_keys
from mcp_gateway.config import GatewaySettings
from mcp_gateway.connections.budget import RequestBudget
from mcp_gateway.connections.integration import Integration, Integrations, SignIn
from mcp_gateway.connections.keys import load_connection_keys
from mcp_gateway.connections.questions import OpenQuestions
from mcp_gateway.connections.store import ConnectionStore
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.registry.models import ServerEntry
from mcp_gateway.sends.store import ApprovalStore
from mcp_gateway.upstream.egress import EgressGuardTransport


@dataclass(frozen=True, slots=True, repr=False)
class Parts:
    """What an integration is built from. Its tables are shared, its rows aren't."""

    name: str
    server: ServerEntry
    settings: GatewaySettings
    operator: AsyncEngine
    writer: AsyncEngine
    approvals: ApprovalStore
    keys: KeyRing
    index_keys: KeyRing

    def transport(self) -> httpx2.AsyncBaseTransport:
        """For every request to the vendor."""

        return EgressGuardTransport(
            httpx2.AsyncHTTPTransport(), allowed=self.settings.EGRESS_ALLOWLIST
        )

    def connections(self, sign_in: SignIn) -> ConnectionStore:
        return ConnectionStore(
            integration=self.name,
            operator=self.operator,
            writer=self.writer,
            sign_in=sign_in,
            keys=self.keys,
            index_keys=self.index_keys,
        )

    def questions(self) -> OpenQuestions:
        return OpenQuestions(
            integration=self.name, engine=self.writer, approvals=self.approvals, keys=self.keys
        )

    def budget(self, requests: int) -> RequestBudget:
        """That many in any 24 hours."""

        return RequestBudget(
            integration=self.name,
            engine=self.writer,
            budget=requests,
            timeout_s=self.settings.AUDIT_SAVE_TIMEOUT_S,
        )


Builder = Callable[[Parts], Integration]


def build_integrations(
    settings: GatewaySettings,
    *,
    builders: Mapping[str, Builder],
    registry: ServerRegistry,
    operator: AsyncEngine,
    writer: AsyncEngine,
    approvals: ApprovalStore,
) -> Integrations:
    """ValueError or AuditConfigurationError: half of an integration never starts."""

    enabled: dict[str, Integration] = {}
    for server in registry.servers():
        name = server.integration
        if name is None:
            continue
        if name not in builders:
            raise ValueError(f"'{server.name}' is for the unknown integration '{name}'.")
        if server.name not in settings.ENABLED_SERVERS:
            continue
        if name in enabled:
            raise ValueError(f"Two enabled servers are for the integration '{name}'.")
        audit_keys = load_audit_keys(settings)
        enabled[name] = builders[name](
            Parts(
                name=name,
                server=server,
                settings=settings,
                operator=operator,
                writer=writer,
                approvals=approvals,
                keys=load_connection_keys(settings, audit_keys),
                index_keys=audit_keys.index,
            )
        )
    return Integrations(known=tuple(builders), enabled=enabled)
