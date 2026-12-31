"""Builds the switches from the settings, for the gateway and for its command."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.keys import AuditKeys, load_audit_keys
from mcp_gateway.config import GatewaySettings
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.sends.switches import SwitchStore


def build_switches(
    settings: GatewaySettings,
    *,
    engine: AsyncEngine,
    registry: ServerRegistry,
    keys: AuditKeys | None = None,
) -> SwitchStore:
    """``engine``: with the operator's role."""

    return SwitchStore(
        engine=engine,
        registry=registry,
        keys=keys or load_audit_keys(settings),
        retention=timedelta(days=settings.AUDIT_RETENTION_DAYS),
        block_writes=settings.BLOCK_WRITES,
        # From the claim to its end being saved.
        longest_send=timedelta(
            seconds=settings.UPSTREAM_CONNECT_TIMEOUT_S
            + settings.UPSTREAM_CALL_TIMEOUT_S
            + settings.AUDIT_SAVE_TIMEOUT_S
        ),
    )
