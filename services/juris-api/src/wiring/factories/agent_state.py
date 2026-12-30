"""
Factory for the cleanup of saved agent state (API and wiring/cli).
"""

from __future__ import annotations

from adapters.persistence.sqlalchemy.advisory_lock import AdvisoryLock
from adapters.persistence.sqlalchemy.session import engine, session_factory
from agentic.execution.config import ExecutionTimeoutPolicy
from application.services.agent_runs import RUN_LIMIT_MARGIN_S
from application.services.agent_state_cleanup import AgentStateCleanup


def create_agent_state_cleanup() -> AgentStateCleanup:
    return AgentStateCleanup(
        session_factory=session_factory,
        lock=AdvisoryLock(engine=engine, prefix="cleanup"),
        # For runs without a row: the longest a run may take.
        run_limit_s=ExecutionTimeoutPolicy().timeout_seconds + RUN_LIMIT_MARGIN_S,
    )
