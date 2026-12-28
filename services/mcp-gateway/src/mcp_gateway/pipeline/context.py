"""Per-request values the pipeline steps share."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is calling: the user a verified token was issued for."""

    user_id: str
    issuer: str
    token_id: str


@dataclass(frozen=True, slots=True)
class CallContext:
    """Set by the HTTP layer once the caller is authenticated."""

    principal: Principal
    server: str
