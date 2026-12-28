"""JWK Set schema (RFC 7517), for the MCP gateway's token keys."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class JsonWebKey(BaseModel):
    """One public P-256 signing key."""

    kty: Literal["EC"]
    crv: Literal["P-256"]
    x: str
    y: str
    kid: str
    use: Literal["sig"]
    alg: Literal["ES256"]


class JsonWebKeySet(BaseModel):
    keys: list[JsonWebKey] = Field(
        description="Active keys: the signing key, then the secondary one during a "
        "rotation. Empty while the MCP gateway is off.",
    )
