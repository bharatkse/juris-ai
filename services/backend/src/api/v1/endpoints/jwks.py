"""
Public keys for the tokens the API sends to the MCP gateway.

Public, and a bare JWK Set instead of an ApiResponse: JWT libraries fetch it
without a token and expect exactly this shape (RFC 7517).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from api.dependencies.mcp_gateway import get_gateway_jwks
from api.schemas.jwks import JsonWebKeySet

router = APIRouter(prefix="/.well-known", tags=["MCP gateway"])


@router.get(
    "/jwks.json",
    response_model=JsonWebKeySet,
    summary="Public keys of the MCP gateway tokens",
)
async def jwks(keys: dict[str, Any] = Depends(get_gateway_jwks)) -> dict[str, Any]:
    return keys
