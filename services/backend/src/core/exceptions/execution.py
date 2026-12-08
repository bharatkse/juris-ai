"""
Execution exceptions.

Execution exceptions are raised while executing an execution plan.

These exceptions inherit from ``AIError`` and represent failures that
occur after planning has completed and execution has begun.

Execution Pipeline:

Execution Plan
        │
        ▼
Executor
        │
        ▼
LangGraph Execution Runtime
        │
        ▼
Agent Execution
        │
        ▼
Tool Execution
        │
        ▼
Response Aggregation
"""

from __future__ import annotations

from core.constants import (
    ERROR_COLLABORATION,
    ERROR_EXECUTION,
    ERROR_EXECUTION_TIMEOUT,
    ERROR_STEP_EXECUTION,
    HTTP_504_GATEWAY_TIMEOUT,
)
from core.exceptions.base import AIError


class ExecutionError(AIError):
    """
    Base exception for execution failures.
    """

    error_code = ERROR_EXECUTION
    default_message = "Execution failed."


class ExecutionTimeoutError(ExecutionError):
    """
    Raised when the plan's execution runs out of the turn's time
    (turn.deadline_s, or the graph timeout) before the agent produced an
    answer. Typed, with a message written for the client, so the stream
    ends with a clear EXECUTION_TIMEOUT instead of a generic
    EXECUTION_ERROR (2026-12-07: a turn that ran out of time while a
    model loaded ended with an empty body and a generic error).
    """

    status_code = HTTP_504_GATEWAY_TIMEOUT
    error_code = ERROR_EXECUTION_TIMEOUT
    expose_message = True

    def __init__(self, *, timeout_seconds: float) -> None:
        self.timeout_seconds = timeout_seconds

        super().__init__(
            "I ran out of time before I could finish this answer "
            f"(the {timeout_seconds:.0f}-second limit). Please try again.",
        )


class StepExecutionError(ExecutionError):
    """
    Raised when execution of a plan step fails.

    Examples:
        - Agent execution failed
        - Tool execution failed
        - Unexpected runtime exception
    """

    error_code = ERROR_STEP_EXECUTION
    default_message = "Execution step failed."


class CollaborationError(ExecutionError):
    """
    Raised when collaboration between agents fails.

    Examples:
        - Collaboration bus failure
        - Invalid agent message
        - Agent communication timeout
    """

    error_code = ERROR_COLLABORATION
    default_message = "Agent collaboration failed."
