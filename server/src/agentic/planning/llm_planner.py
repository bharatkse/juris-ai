"""
LLM-backed execution plan generator.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from langsmith import traceable

from adapters.clients.llm.base import LLMClient
from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from agentic.planning.capabilities import AgentCapabilityCatalog
from agentic.planning.prompts.planning import PlanningPromptBuilder
from core.deadline import deadline_within, remaining_seconds
from core.dto.clients.llm import LLMRequestDTO
from core.dto.inference import InferencePolicy, LLMTask
from core.dto.planning import ExecutionPlanDTO, ExecutionStepDTO, PlanningRequestDTO
from core.exceptions.client import ClientError, ClientInvalidResponseError, ClientTimeoutError
from core.exceptions.planning import (
    LocalRoutingUnavailableError,
    PlanningTimeoutError,
    PlanningUnavailableError,
)
from core.models.planning import ExecutionPlanResponseSchema

log = get_logger(__name__)

# Default for settings.llm.PLANNER_TIMEOUT_S (review R18).
DEFAULT_PLANNER_TIMEOUT_SECONDS = 45.0

# Don't start the failover call with less than this left of the request's
# deadline: Groq answers a plan in ~1 s, 12-14 s when its per-minute token
# limit is reached (scripts/bench_planner.py, 2026-09-30).
DEFAULT_MIN_FALLBACK_SECONDS = 5.0

# Default for settings.llm.PLANNER_UNAVAILABLE_RETRY_AFTER_S.
DEFAULT_UNAVAILABLE_RETRY_AFTER_SECONDS = 30


@dataclass(frozen=True, slots=True)
class PlannerRouting:
    """
    How one plan is made (runtime settings, read per request by wiring):
    local_only -- no failover, failures are LocalRoutingUnavailableError;
    use_fallback -- ask the failover client when the local call fails;
    timeout_seconds -- the local call's limit (planner.timeout_s);
    budget_model -- fit the prompt to this model's budget (local routing).
    """

    local_only: bool
    use_fallback: bool
    timeout_seconds: float
    budget_model: str | None = None
    base_url: str | None = None


class LLMPlanGenerator:
    """
    Generates execution plans using a language model.

    The language model is responsible for generating the
    complete planning result in a single structured call,
    including:

        - intent,
        - execution mode,
        - execution steps,
        - step dependencies,
        - plan metadata.
    """

    def __init__(
        self,
        *,
        llm_client: LLMClient,
        prompt_builder: PlanningPromptBuilder,
        capability_catalog: AgentCapabilityCatalog,
        inference_policy: InferencePolicy | None = None,
        timeout_seconds: float = DEFAULT_PLANNER_TIMEOUT_SECONDS,
        fallback_llm_client: LLMClient | None = None,
        min_fallback_seconds: float = DEFAULT_MIN_FALLBACK_SECONDS,
        unavailable_retry_after_seconds: int = DEFAULT_UNAVAILABLE_RETRY_AFTER_SECONDS,
        circuit_failures: int | None = None,
        circuit_open_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        local_only_base_url: str | None = None,
        local_only: bool = False,
        routing: Callable[[], PlannerRouting] | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero.")

        # Local-model circuit breaker (settings.llm.PLANNER_CIRCUIT_*):
        # after circuit_failures consecutive primary failures, plans go
        # straight to the failover client for circuit_open_seconds, so a
        # down or overloaded Ollama doesn't cost every request
        # PLANNER_TIMEOUT_S. None: no breaker. Only with a failover client.
        self._circuit_failures = circuit_failures
        self._circuit_open_seconds = circuit_open_seconds
        self._clock = clock
        self._primary_failures = 0
        self._circuit_open_until = 0.0

        self._llm = llm_client
        # ROUTING_LLM_PROVIDER=local without LOCAL_ROUTING_FALLBACK_TO_REMOTE
        # (config/features.py): a failed local call is
        # LocalRoutingUnavailableError, logged with the model's base URL.
        if local_only and fallback_llm_client is not None:
            raise ValueError("local_only planning takes no fallback_llm_client.")
        self._local_only = local_only
        # Per-request routing (routing.provider and friends, wiring/factories/
        # planner.py). None: the fixed constructor values.
        self._routing_fn = routing
        self._local_only_base_url = local_only_base_url
        # Asked once when the primary (local) call times out or fails
        # (settings.llm.PLANNER_FAILOVER_PROVIDER); None: no failover.
        self._fallback_llm = fallback_llm_client
        self._min_fallback_seconds = min_fallback_seconds
        # Retry-After for PlanningUnavailableError (503): every provider
        # errored before any time limit was reached.
        self._unavailable_retry_after_seconds = unavailable_retry_after_seconds
        # Bound on the planner's LLM call (settings.llm.PLANNER_TIMEOUT_S,
        # review R18): a hung or very slow local model must not hold the
        # request open indefinitely.
        self._timeout_seconds = timeout_seconds
        self._prompt_builder = prompt_builder
        self._capability_catalog = capability_catalog
        # Planning produces a single structured decision (the execution
        # plan) consumed programmatically, not prose read by a user --
        # same inference intent as an agent's STRUCTURED_DECISION
        # (TOOL_CALL) reasoning. Previously this request carried no
        # inference config at all, silently falling back to
        # LLMInferenceConfig's bare dataclass default (temperature=0.2)
        # instead of a deliberate, low/deterministic setting -- fixed
        # here rather than relying on that default being low enough by
        # accident.
        self._inference_policy = inference_policy or InferencePolicy()

    @traceable(
        name="planner",
        run_type="chain",
    )
    async def generate(
        self,
        *,
        request: PlanningRequestDTO,
    ) -> ExecutionPlanDTO:
        """
        Generate an execution plan for the supplied request.

        The LLM determines the intent and execution mode
        as part of the same structured response.

        The model is told which agents it may assign steps to and the
        tools each one's policy allows, read from the agent policies at
        call time, so it doesn't plan steps no agent can carry out.
        """

        request = replace(
            request,
            agent_capabilities=await self._capability_catalog.describe(),
        )

        routing = self._routing()
        llm_request = (
            self._prompt_builder.build(request=request, budget_model=routing.budget_model)
            if self._routing_fn is not None
            else self._prompt_builder.build(request=request)
        )

        inference = self._inference_policy.resolve(
            LLMTask.STRUCTURED_DECISION,
            model=llm_request.inference.model,
            top_p=llm_request.inference.top_p,
            max_output_tokens=llm_request.inference.max_output_tokens,
            structured_output=True,
        )
        llm_request = replace(llm_request, inference=inference)

        response = await self._generate_within_timeout(llm_request, routing)

        return self._to_execution_plan(
            response=response,
        )

    def _routing(self) -> PlannerRouting:
        if self._routing_fn is not None:
            return self._routing_fn()
        return PlannerRouting(
            local_only=self._local_only,
            use_fallback=self._fallback_llm is not None,
            timeout_seconds=self._timeout_seconds,
            base_url=self._local_only_base_url,
        )

    async def _generate_within_timeout(
        self,
        llm_request: LLMRequestDTO,
        routing: PlannerRouting,
    ) -> ExecutionPlanResponseSchema:
        """
        The planner's LLM call, bounded by the planner timeout or the
        request's deadline, whichever is closer. The call runs under that
        deadline (core.deadline), so a FailoverLLMClient around the
        planner's client can see how long is left.

        With a failover client, a primary call that times out or fails
        with a client error is asked once of the failover client, bounded
        by what is left of the request's deadline (the planner timeout
        when there is none). Less than min_fallback_seconds left: no
        second call. A plan neither provider produced is
        PlanningUnavailableError (503) when both calls failed with a
        client error, and PlanningTimeoutError (504) when either call
        timed out or there was no time left for the second. Without a
        failover client: a timeout is 504, a client error 503.
        """

        timeout = self._bounded(routing.timeout_seconds)
        fallback = self._fallback_llm if routing.use_fallback and not routing.local_only else None

        if fallback is not None and self._circuit_open():
            log.info(
                "Planner skips the local model: its circuit is open.",
                extra={
                    "operation": "generate_plan",
                    "open_for_seconds": round(self._circuit_open_until - self._clock(), 1),
                },
            )
            return await self._generate_on_fallback(
                fallback,
                llm_request,
                routing=routing,
                reason="circuit_open",
                primary_timeout=0.0,
                primary_timed_out=False,
            )

        try:
            response = await self._generate_bounded(self._llm, llm_request, timeout)
        except (TimeoutError, ClientError) as exc:
            self._record_primary_failure()
            if fallback is None:
                if routing.local_only:
                    raise self._local_routing_unavailable(exc, timeout, routing) from exc
                if isinstance(exc, TimeoutError):
                    log.warning(
                        "Planner LLM call timed out.",
                        extra={"operation": "generate_plan", "timeout_seconds": round(timeout, 1)},
                    )
                    raise PlanningTimeoutError(timeout_seconds=timeout) from exc
                # The only provider errored: unavailable, as when both
                # providers error with failover on.
                raise PlanningUnavailableError(
                    retry_after_seconds=self._unavailable_retry_after_seconds
                ) from exc

            return await self._generate_on_fallback(
                fallback,
                llm_request,
                routing=routing,
                reason=type(exc).__name__,
                primary_timeout=timeout,
                primary_timed_out=isinstance(exc, TimeoutError),
            )

        self._primary_failures = 0
        return response

    def _local_routing_unavailable(
        self,
        exc: BaseException,
        timeout: float,
        routing: PlannerRouting,
    ) -> LocalRoutingUnavailableError:
        reason = (
            "timeout"
            if isinstance(exc, TimeoutError | ClientTimeoutError)
            else "invalid_response"
            if isinstance(exc, ClientInvalidResponseError)
            else "unavailable"
        )
        log.error(
            "Local routing model unavailable; no remote fallback (ROUTING_LLM_PROVIDER=local).",
            extra={
                "operation": "generate_plan",
                "routing_provider": "local",
                "reason": reason,
                "error_type": type(exc).__name__,
                "base_url": routing.base_url,
                "model": self._llm.model,
                "timeout_seconds": round(timeout, 1),
            },
        )
        return LocalRoutingUnavailableError(
            reason=reason,
            retry_after_seconds=self._unavailable_retry_after_seconds,
        )

    def _circuit_open(self) -> bool:
        return self._circuit_failures is not None and self._clock() < self._circuit_open_until

    def _record_primary_failure(self) -> None:
        if self._circuit_failures is None:
            return
        self._primary_failures += 1
        if self._primary_failures >= self._circuit_failures:
            self._circuit_open_until = self._clock() + self._circuit_open_seconds
            self._primary_failures = 0
            log.warning(
                "Planner local-model circuit opened.",
                extra={
                    "operation": "generate_plan",
                    "open_seconds": self._circuit_open_seconds,
                },
            )

    async def _generate_on_fallback(
        self,
        fallback: LLMClient,
        llm_request: LLMRequestDTO,
        *,
        routing: PlannerRouting,
        reason: str,
        primary_timeout: float,
        primary_timed_out: bool,
    ) -> ExecutionPlanResponseSchema:
        """The failover half of _generate_within_timeout()."""

        primary = self._llm.provider
        budget = self._bounded(routing.timeout_seconds, request_deadline_only=True)

        if budget < self._min_fallback_seconds:
            metrics.record_llm_failover(
                primary=primary,
                fallback=fallback.provider,
                reason=reason,
                outcome="skipped_deadline",
            )
            log.warning(
                "Planner LLM call failed with too little time left to fail over.",
                extra={
                    "operation": "generate_plan",
                    "reason": reason,
                    "remaining_seconds": round(budget, 1),
                },
            )
            raise PlanningTimeoutError(timeout_seconds=primary_timeout)

        metrics.record_llm_failover(
            primary=primary,
            fallback=fallback.provider,
            reason=reason,
            outcome="attempted",
        )
        log.warning(
            "Planner LLM call failed; asking the failover provider.",
            extra={
                "operation": "generate_plan",
                "primary": primary,
                "fallback": fallback.provider,
                "reason": reason,
                "budget_seconds": round(budget, 1),
            },
        )

        try:
            return await self._generate_bounded(fallback, llm_request, budget)
        except (TimeoutError, ClientError) as exc:
            metrics.record_llm_failover(
                primary=primary,
                fallback=fallback.provider,
                reason=reason,
                outcome="failed",
            )
            log.warning(
                "Planner failover call failed too.",
                extra={
                    "operation": "generate_plan",
                    "fallback": fallback.provider,
                    "error_type": type(exc).__name__,
                },
            )
            if not primary_timed_out and isinstance(exc, ClientError):
                raise PlanningUnavailableError(
                    retry_after_seconds=self._unavailable_retry_after_seconds
                ) from exc
            raise PlanningTimeoutError(timeout_seconds=primary_timeout + budget) from exc

    def _bounded(self, seconds: float, *, request_deadline_only: bool = False) -> float:
        """
        seconds, or what is left of the request's deadline if that is
        sooner. With request_deadline_only, what is left of the deadline
        (seconds only when there is none).
        """

        remaining = remaining_seconds()

        if remaining is None:
            return seconds

        return max(remaining if request_deadline_only else min(seconds, remaining), 0.0)

    async def _generate_bounded(
        self,
        client: LLMClient,
        llm_request: LLMRequestDTO,
        timeout: float,
    ) -> ExecutionPlanResponseSchema:
        with deadline_within(timeout):
            async with asyncio.timeout(timeout):
                return await client.generate_structured(
                    request=llm_request,
                    response_model=ExecutionPlanResponseSchema,
                )

    @staticmethod
    def _to_execution_plan(
        *,
        response: ExecutionPlanResponseSchema,
    ) -> ExecutionPlanDTO:
        """
        Convert the provider-facing Pydantic response
        into the domain execution plan.
        """

        return ExecutionPlanDTO(
            intent=response.intent,
            mode=response.mode,
            steps=tuple(
                ExecutionStepDTO(
                    id=step.id,
                    agent=step.agent,
                    instruction=step.instruction,
                    depends_on=step.depends_on,
                    stage=step.stage,
                    arguments=step.arguments,
                )
                for step in response.steps
            ),
            metadata=response.metadata,
        )
