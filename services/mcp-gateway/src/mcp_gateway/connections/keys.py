"""The key ring that wraps what is kept for connections (tables.py)."""

from __future__ import annotations

from juris_crypto import KeyConfigurationError, KeyRing, require_distinct

from mcp_gateway.audit.keys import AuditConfigurationError, AuditKeys, load_ring
from mcp_gateway.config import GatewaySettings


def load_connection_keys(settings: GatewaySettings, audit_keys: AuditKeys) -> KeyRing:
    keys = load_ring(settings, "CONNECTION_KEYS", purpose="connection")
    try:
        require_distinct(audit_keys.content, audit_keys.index, audit_keys.chain, keys)
    except KeyConfigurationError as exc:
        raise AuditConfigurationError(str(exc)) from None
    return keys
