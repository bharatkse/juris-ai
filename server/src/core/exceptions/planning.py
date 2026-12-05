"""
Planning exceptions.

Planning exceptions are raised while constructing execution
plans or validating generated plans.

These exceptions inherit from ``AIError`` and indicate failures
during the planning phase of the AI orchestration pipeline.

Planning Pipeline:

Plan Template Resolver
        │
        ├── match
        │
        ▼
ExecutionPlan
        │
        └── no match
                │
                ▼
        LLM Plan Generator
                │
                ▼
        Plan Validator
"""

from __future__ import annotations

from core.constants import (
    ERROR_PLAN_GENERATION,
    ERROR_PLAN_VALIDATION,
    ERROR_PLANNING,
    ERROR_PLANNING_LOCAL_MODEL_UNAVAILABLE,
    ERROR_PLANNING_TIMEOUT,
    ERROR_PLANNING_UNAVAILABLE,
    HTTP_503_SERVICE_UNAVAILABLE,
    HTTP_504_GATEWAY_TIMEOUT,
)
from core.exceptions.base import AIError


class PlanningError(AIError):
    """
    Base exception for planning failures.
    """

    error_code = ERROR_PLANNING
    default_message = "Planning operation failed."


class PlanGenerationError(PlanningError):
    """
    Raised when execution plan generation fails.

    Examples:
        - Plan template resolution failed
        - LLM returned an invalid plan
        - Planner could not construct an execution plan
    """

    error_code = ERROR_PLAN_GENERATION
    default_message = "Execution plan generation failed."


class PlanningTimeoutError(PlanningError):
    """
    Raised when the planner's LLM call doesn't finish within
    PLANNER_TIMEOUT_S, or within what is left of the request's deadline
    (review R18). The call is cancelled; nothing has been executed.
    """

    status_code = HTTP_504_GATEWAY_TIMEOUT
    error_code = ERROR_PLANNING_TIMEOUT
    expose_message = True

    def __init__(self, *, timeout_seconds: float) -> None:
        self.timeout_seconds = timeout_seconds

        super().__init__(
            f"Planning did not finish within {timeout_seconds:.0f} seconds. Please try again.",
        )


class PlanningUnavailableError(PlanningError):
    """
    Raised when every planner provider failed with an error (the local
    model, then the failover provider if one is set) before any time
    limit was reached:
    the providers are unavailable, not slow. Nothing has been executed.
    Sent with Retry-After (PLANNER_UNAVAILABLE_RETRY_AFTER_S).
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = ERROR_PLANNING_UNAVAILABLE
    expose_message = True

    def __init__(self, *, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds

        super().__init__(
            "Planning is unavailable right now. "
            f"Please try again in {retry_after_seconds} seconds.",
            details={"retry_after_seconds": retry_after_seconds},
            headers={"Retry-After": str(retry_after_seconds)},
        )


class LocalRoutingUnavailableError(PlanningUnavailableError):
    """
    Raised with ROUTING_LLM_PROVIDER=local (a temporary debug mode) when
    the local planning model is unreachable, errors, or doesn't answer in
    time, and LOCAL_ROUTING_FALLBACK_TO_REMOTE is off, so no other
    provider is asked. Nothing has been executed. ``reason`` is
    "timeout" or "unavailable".
    """

    error_code = ERROR_PLANNING_LOCAL_MODEL_UNAVAILABLE

    def __init__(self, *, reason: str, retry_after_seconds: int) -> None:
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds

        # PlanningError's constructor, not PlanningUnavailableError's: same
        # status, Retry-After and handling, its own message.
        PlanningError.__init__(
            self,
            "The local routing model is unavailable"
            + (" (it did not answer in time)" if reason == "timeout" else "")
            + f". Please try again in {retry_after_seconds} seconds.",
            details={"retry_after_seconds": retry_after_seconds, "reason": reason},
            headers={"Retry-After": str(retry_after_seconds)},
        )


class PlanValidationError(PlanningError):
    """
    Raised when an execution plan fails validation.

    Examples:
        - Unknown execution step
        - Circular dependency detected
        - Missing required inputs
        - Invalid execution mode
    """

    error_code = ERROR_PLAN_VALIDATION
    default_message = "Execution plan validation failed."


class PlanTooLargeError(PlanValidationError):
    """
    Raised when a plan has more steps than one turn may run.

    The orchestrator answers it with a normal reply asking the user to
    split the request, instead of an error.
    """

    def __init__(
        self,
        *,
        step_count: int,
        max_steps: int,
    ) -> None:
        self.step_count = step_count
        self.max_steps = max_steps

        super().__init__(
            f"Execution plan has {step_count} steps; at most {max_steps} are allowed.",
        )
