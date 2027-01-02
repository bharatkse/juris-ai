"""Per-request values the pipeline steps share."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Principal:
    """
    Who is calling, from a verified token: the user, their role when it was
    issued, and the agent that acts for them.
    """

    user_id: str
    role: str
    agent: str
    issuer: str
    token_id: str


@dataclass(frozen=True, slots=True)
class CallContext:
    """Set by the HTTP layer once the caller is authenticated."""

    principal: Principal
    server: str
