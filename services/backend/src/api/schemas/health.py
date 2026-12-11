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
