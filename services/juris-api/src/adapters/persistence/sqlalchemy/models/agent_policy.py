"""
Agent policy persistence model.

NOT USED any more: packages/authz/src/juris_authz/policy.yaml replaced it. The
rows are kept as they were for `make authz-compare`; a later migration drops
the table, and this file with it.
"""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin, TimestampMixin


class AgentPolicyModel(
    Base,
    PrimaryKeyMixin,
    TimestampMixin,
):
    """
    One agent's tool-access policy.

    allowed_agents/allow_delegation/require_citations (the rest of
    agentic.policy.schemas.AgentPolicy) are not yet columns here --
    every row resolves to allowed_agents=frozenset(), allow_delegation
    =False, require_citations=False regardless of what's stored,
    matching today's actual behavior (delegation/citations were never
    configurable before this table existed either). Only allowed_tools
    is real, DB-backed policy today.
    """

    __tablename__ = "agent_policies"
    _id_prefix = "apol"

    agent_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        index=True,
    )

    allowed_tools: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
