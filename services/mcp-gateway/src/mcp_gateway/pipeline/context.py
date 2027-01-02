"""Per-request values the pipeline steps share."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Approval:
    """What the user approved: one call, with exactly these arguments."""

    id: str
    server: str
    tool: str
    arguments_hash: str
    # The user's own connection at the vendor, and its address as the keyed
    # hash we gave out. Both or none.
    connection: str | None = None
    account: str | None = None


@dataclass(frozen=True, slots=True)
class Principal:
    """
    Who is calling, from a verified token: the user, their role when it was
    issued, the agent that acts for them, and for a write the user's approval.
    """

    user_id: str
    role: str
    agent: str
    issuer: str
    token_id: str
    approval: Approval | None = None


@dataclass(frozen=True, slots=True)
class CallContext:
    """Set by the HTTP layer once the caller is authenticated."""

    principal: Principal
    server: str
