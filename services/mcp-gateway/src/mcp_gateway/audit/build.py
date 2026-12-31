"""Builds the audit from the settings, for the gateway and for its commands."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.eraser import Eraser
from mcp_gateway.audit.keys import (
    AuditConfigurationError,
    AuditKeys,
    load_audit_keys,
    load_secret,
)
from mcp_gateway.audit.outbox import Outbox
from mcp_gateway.audit.reader import AuditReader
from mcp_gateway.audit.recorder import Recorder
from mcp_gateway.audit.store import AuditStore, create_audit_engine
from mcp_gateway.config import GatewaySettings

# Longest wait for one statement outside the call path.
_OPERATOR_TIMEOUT_S = 30.0


@dataclass(frozen=True, slots=True)
class Audit:
    recorder: Recorder
    eraser: Eraser
    reader: AuditReader
    operator_engine: AsyncEngine
    # Of the call path. Closed with the recorder.
    writer_engine: AsyncEngine


def build_audit(settings: GatewaySettings) -> Audit:
    """AuditConfigurationError unless every key, both roles and the outbox are there."""

    keys = load_audit_keys(settings)
    outbox = build_outbox(settings, keys)
    retention = timedelta(days=settings.AUDIT_RETENTION_DAYS)
    operator_engine = build_operator_engine(settings)
    writer_engine = create_audit_engine(
        load_secret(settings, "AUDIT_DATABASE_URL"), timeout_s=settings.AUDIT_SAVE_TIMEOUT_S
    )
    return Audit(
        recorder=Recorder(
            store=AuditStore(
                engine=writer_engine,
                chain=keys.chain,
                retention=retention,
                timeout_s=settings.AUDIT_SAVE_TIMEOUT_S,
            ),
            outbox=outbox,
            keys=keys,
            save_timeout_s=settings.AUDIT_SAVE_TIMEOUT_S,
            max_content_bytes=settings.AUDIT_MAX_CONTENT_KB * 1024,
        ),
        eraser=Eraser(engine=operator_engine, chain=keys.chain, outbox=outbox, retention=retention),
        reader=AuditReader(engine=operator_engine, keys=keys, retention=retention),
        operator_engine=operator_engine,
        writer_engine=writer_engine,
    )


def build_operator_engine(settings: GatewaySettings) -> AsyncEngine:
    return create_audit_engine(
        load_secret(settings, "AUDIT_OPERATOR_DATABASE_URL"),
        timeout_s=_OPERATOR_TIMEOUT_S,
        pool_size=2,
    )


def build_outbox(settings: GatewaySettings, keys: AuditKeys) -> Outbox:
    if settings.AUDIT_OUTBOX_DIR is None:
        raise AuditConfigurationError(
            "MCP_GATEWAY_AUDIT_OUTBOX_DIR is not set: a directory that outlives the container."
        )
    outbox = Outbox(
        directory=settings.AUDIT_OUTBOX_DIR,
        kek=keys.content,
        max_bytes=settings.AUDIT_OUTBOX_MAX_MB * 1024 * 1024,
    )
    try:
        outbox.prepare()
    except OSError as exc:
        raise AuditConfigurationError(
            f"MCP_GATEWAY_AUDIT_OUTBOX_DIR can't be used ({type(exc).__name__})."
        ) from None
    return outbox
