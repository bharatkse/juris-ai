"""
Health check response schema.
"""

from __future__ import annotations

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """
    ``data`` of ``GET /health``. Field order is the wire order.
    """

    status: str

    service: str

    version: str

    environment: str

    # Left out while the MCP gateway is off. Per server that goes through it:
    # "ready", "unavailable" (not confirmed, retried), "policy_mismatch" (the
    # gateway has another access policy, retried) or "refused" (a sandbox in
    # production). Never affects ``status``: the rest keeps working.
    mcp_gateway: dict[str, str] | None = None
