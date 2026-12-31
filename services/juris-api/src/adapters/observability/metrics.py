"""
Application metrics.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from opentelemetry.metrics import Counter, Histogram
from opentelemetry.metrics import _Gauge as Gauge

from adapters.observability.telemetry import get_meter
from core.dto.clients.llm import LLMTokenUsageDTO


class ApplicationMetrics:
    """Application-level OpenTelemetry metrics."""

    def __init__(self) -> None:
        """Initialize application metrics."""

        meter = get_meter("juris-agentic.application")

        self.health_checks: Counter = meter.create_counter(
            name="juris_ai_health_checks",
            description="Number of health checks.",
            unit="1",
        )

        self.cache_requests: Counter = meter.create_counter(
            name="juris_ai_cache_requests_total",
            description=(
                "Cache lookups, labeled by result (hit|miss) and which cache " "(embedding|judge)."
            ),
            unit="1",
        )

        self.llm_user_roles_cache: Counter = meter.create_counter(
            name="juris_ai_llm_user_roles_cache_total",
            description=(
                "Reads of a user's LLM role picks from the Redis cache "
                "(application/services/user_llm_settings.py UserRolePicks), by result "
                "(hit|miss|error); a miss or an error reads the database."
            ),
        )
        self.cache_unavailable: Counter = meter.create_counter(
            name="juris_ai_cache_unavailable_total",
            description=(
                "Cache reads and writes that didn't reach the backend, labeled by "
                "backend, cache (embedding|judge|other), operation (get|set) and "
                "outcome (error: the call failed; skipped: not tried, within the "
                "retry window after a failure). Each one is a miss or a dropped "
                "write, never a failed request (review R23)."
            ),
            unit="1",
        )

        # Agent decision measurement (review M1): counts only, no content.
        self.agent_decisions: Counter = meter.create_counter(
            name="juris_ai_agent_decisions_total",
            description="Agent reasoning decisions, labeled by agent and decision_type.",
            unit="1",
        )

        self.agent_rejected_decisions: Counter = meter.create_counter(
            name="juris_ai_agent_rejected_decisions_total",
            description=(
                "Agent decisions rejected, labeled by agent and cause (invalid_decision, "
                "policy_denied_unlisted, policy_denied_listed, parse_failure, output_truncated, "
                "tool_params_rejected; planner_argument is counted in addition when the "
                "rejected tool or parameter came from the plan step's arguments)."
            ),
            unit="1",
        )

        self.agent_executions: Counter = meter.create_counter(
            name="juris_ai_agent_executions_total",
            description="Agent executions (one plan step), labeled by agent and termination.",
            unit="1",
        )

        self.agent_execution_tool_calls: Histogram = meter.create_histogram(
            name="juris_ai_agent_execution_tool_calls",
            description="Tool calls per agent execution, labeled by agent.",
            unit="1",
        )

        self.agent_execution_llm_calls: Histogram = meter.create_histogram(
            name="juris_ai_agent_execution_llm_calls",
            description="Reasoning LLM calls per agent execution, labeled by agent.",
            unit="1",
        )

        self.orchestration_fallbacks: Counter = meter.create_counter(
            name="juris_ai_orchestration_fallbacks_total",
            description=(
                "Turns answered with the generic fallback because no agent produced a "
                "response, labeled by reason."
            ),
            unit="1",
        )

        self.llm_call_duration: Histogram = meter.create_histogram(
            name="juris_ai_llm_call_duration_seconds",
            description="LLMClient.generate() call duration, labeled by provider/model.",
            unit="s",
        )

        self.llm_tokens: Counter = meter.create_counter(
            name="juris_ai_llm_tokens_total",
            description=("LLM tokens consumed, labeled by provider/model/type (input|output)."),
            unit="1",
        )

        self.retrieval_searches: Counter = meter.create_counter(
            name="juris_ai_retrieval_searches_total",
            description=(
                "Hybrid retrieval searches, labeled by the mode they ran in "
                "(full|no_rerank|keyword_only|vector_only|unavailable)."
            ),
            unit="1",
        )

        self.llm_failovers: Counter = meter.create_counter(
            name="juris_ai_llm_failovers_total",
            description=(
                "Calls a primary LLM provider couldn't serve, labeled by "
                "primary/fallback provider, reason (error type) and outcome "
                "(attempted|skipped_context|skipped_deadline|skipped_same_provider|failed)."
            ),
            unit="1",
        )

        self.failover_answers_discarded: Counter = meter.create_counter(
            name="juris_ai_failover_answers_discarded_total",
            description=(
                "Answers the local failover model produced that a hosted-only "
                "judge couldn't check and so discarded, labeled by judge "
                "(harmful_content|groundedness)."
            ),
            unit="1",
        )

        self.answer_retries_skipped: Counter = meter.create_counter(
            name="juris_ai_answer_retries_skipped_total",
            description=(
                "Answers the quality gate rejected without its usual retry "
                "(corrective retrieval and re-ask), labeled by reason "
                "(judge_provider_unavailable, similarity_unavailable)."
            ),
            unit="1",
        )

        self.token_quota_rejections: Counter = meter.create_counter(
            name="juris_ai_token_quota_rejections_total",
            description=(
                "Chat requests refused by a token quota, labeled by quota "
                "(per_request|daily|weekly)."
            ),
            unit="1",
        )

        self.input_screens: Counter = meter.create_counter(
            name="juris_ai_input_screens_total",
            description=(
                "Chat messages screened for prompt attacks (review S6), labeled "
                "by outcome (allowed|rejected) and the layer that decided "
                "(heuristic|classifier|fail_closed|none)."
            ),
            unit="1",
        )

        self.input_classifier_calls: Counter = meter.create_counter(
            name="juris_ai_input_classifier_calls_total",
            description=(
                "Prompt-attack classifier runs (one per screened message), "
                "labeled by result (ok|error|timeout). The error rate is "
                "(error + timeout) / all."
            ),
            unit="1",
        )

        self.input_classifier_score: Histogram = meter.create_histogram(
            name="juris_ai_guardrail_input_classifier_score",
            description=(
                "Prompt-attack classifier score per screened message (the "
                "highest over its windows, 0-1)."
            ),
            unit="1",
            # Fine near both ends: benign messages sit below 0.1, attacks
            # above 0.99, and the thresholds people try are 0.5-0.9.
            explicit_bucket_boundaries_advisory=[
                0.01,
                0.05,
                0.1,
                0.25,
                0.5,
                0.7,
                0.9,
                0.95,
                0.99,
                1.0,
            ],
        )

        self.input_flagged: Counter = meter.create_counter(
            name="juris_ai_guardrail_input_flagged_total",
            description=(
                "Chat messages whose classifier score reached "
                "INPUT_GUARD_THRESHOLD, labeled by action (monitor: allowed "
                "and logged; reject: refused)."
            ),
            unit="1",
        )

        self.memory_instruction_rejected: Counter = meter.create_counter(
            name="juris_ai_memory_instruction_rejected_total",
            description=(
                "Memories refused because they read as an instruction to the "
                "assistant (stored-instruction rules), labeled by source "
                "(extraction: skipped; api: 422 MEMORY_CONTENT_REJECTED; "
                "prompt: a stored memory left out of a prompt)."
            ),
            unit="1",
        )

        self.token_quota_threshold_crossings: Counter = meter.create_counter(
            name="juris_ai_token_quota_threshold_crossings_total",
            description=(
                "Turns that took a user's tokens across a fraction of a "
                "quota window's limit, labeled by threshold (0.8) and "
                "quota_window (daily|weekly)."
            ),
            unit="1",
        )

        self.token_quota_errors: Counter = meter.create_counter(
            name="juris_ai_token_quota_errors_total",
            description=(
                "Quota counter reads or writes that failed (the turn went on "
                "without the quota: fail-open), labeled by operation (read|write)."
            ),
            unit="1",
        )

        self.llm_call_token_usage_dropped: Counter = meter.create_counter(
            name="juris_ai_llm_call_token_usage_dropped_total",
            description=(
                "LLM calls whose token usage was not stored, labeled by reason: "
                "queue_full (the recorder fell behind) or write_failed (the "
                "database refused the batch)."
            ),
            unit="1",
        )

        self.llm_credential_decrypt_failures: Counter = meter.create_counter(
            name="juris_ai_llm_credential_decrypt_failures_total",
            description=(
                "Stored provider API keys that couldn't be decrypted at call "
                "time (tampered, or sealed under a master key version that "
                "isn't configured), labeled by provider."
            ),
            unit="1",
        )

        self.agent_state_cleanup: Counter = meter.create_counter(
            name="juris_ai_agent_state_cleanup_total",
            description=(
                "Runs of deleted conversations handled by the saved-state cleanup, "
                "labeled by result (deleted; late_write: written after it was "
                "deleted, and deleted again; finished; failed: tried again later)."
            ),
            unit="1",
        )

        self.conversation_purge: Counter = meter.create_counter(
            name="juris_ai_conversation_purge_total",
            description=(
                "Deleted conversations handled by the purge, labeled by result "
                "(purged; failed: tried again later)."
            ),
            unit="1",
        )

        self.mcp_audit_state: Gauge = meter.create_gauge(
            name="juris_ai_mcp_audit_state",
            description=(
                "1 for the state of the MCP gateway's audit, labeled by state (ok; "
                "degraded: records wait for the database; failing: the outcome of a "
                "call is saved nowhere yet and writes are refused; unknown: the "
                "gateway doesn't answer). Absent while the gateway is off."
            ),
            unit="1",
        )

        self.overdue_conversations: Gauge = meter.create_gauge(
            name="juris_ai_conversation_purge_overdue",
            description=(
                "Deleted conversations more than 7 days past their purge, labeled by "
                "what they wait for (agent_state, run_record, sending, stored_files; "
                "not_blocked: it failed, the backlog is long, or purging isn't "
                "confirmed; no_key: a retention key is missing, and every chat "
                "that is due counts). Each API process reports the same number."
            ),
            unit="1",
        )

    def set_mcp_audit_state(self, state: str, *, states: Iterable[str]) -> None:
        """1 for ``state``, 0 for the others."""

        for name in states:
            self.mcp_audit_state.set(int(name == state), attributes={"state": name})

    def record_agent_state_cleanup(self, *, result: str) -> None:
        """One run handled by AgentStateCleanup."""

        self.agent_state_cleanup.add(1, attributes={"result": result})

    def record_conversation_purge(self, *, result: str) -> None:
        """One conversation handled by ConversationPurge."""

        self.conversation_purge.add(1, attributes={"result": result})

    def set_overdue_conversations(self, count: int, *, reason: str) -> None:
        self.overdue_conversations.set(count, attributes={"reason": reason})

    def increment_health_checks(
        self,
        *,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """Increment the health check counter."""

        self.health_checks.add(
            1,
            attributes=attributes,
        )

    def record_cache_request(
        self,
        *,
        result: Literal["hit", "miss"],
        cache: str,
        count: int = 1,
    ) -> None:
        """
        Record cache lookup outcome(s).

        `count` lets a batch lookup (e.g.
        CachingEmbeddingProvider.embed(), which checks one cache entry
        per text in a batch) record its hits/misses in two calls total
        rather than looping once per text.
        """

        self.cache_requests.add(
            count,
            attributes={
                "result": result,
                "cache": cache,
            },
        )

    def record_llm_user_roles_cache(self, *, result: Literal["hit", "miss", "error"]) -> None:
        """One read (or a failed write) of a user's cached LLM role picks."""

        self.llm_user_roles_cache.add(1, attributes={"result": result})

    def record_cache_unavailable(
        self,
        *,
        backend: str,
        cache: str,
        operation: Literal["get", "set"],
        outcome: Literal["error", "skipped"],
    ) -> None:
        """
        Record one cache read or write that didn't reach the backend
        (adapters/cache/fail_open.py).
        """

        self.cache_unavailable.add(
            1,
            attributes={
                "backend": backend,
                "cache": cache,
                "operation": operation,
                "outcome": outcome,
            },
        )

    def record_agent_decision(self, *, agent: str, decision_type: str) -> None:
        """Record one agent reasoning decision (review M1)."""

        self.agent_decisions.add(1, attributes={"agent": agent, "decision_type": decision_type})

    def record_rejected_decision(self, *, agent: str, cause: str) -> None:
        """Record one rejected agent decision by cause (review M1)."""

        self.agent_rejected_decisions.add(1, attributes={"agent": agent, "cause": cause})

    def record_agent_execution(
        self,
        *,
        agent: str,
        termination: str,
        tool_calls: int,
        llm_calls: int,
    ) -> None:
        """Record one finished agent execution and what it used (review M1)."""

        self.agent_executions.add(1, attributes={"agent": agent, "termination": termination})
        self.agent_execution_tool_calls.record(tool_calls, attributes={"agent": agent})
        self.agent_execution_llm_calls.record(llm_calls, attributes={"agent": agent})

    def record_orchestration_fallback(self, *, reason: str) -> None:
        """Record a turn answered with the generic fallback (review M1)."""

        self.orchestration_fallbacks.add(1, attributes={"reason": reason})

    def record_llm_call(
        self,
        *,
        provider: str,
        model: str,
        duration: float,
        usage: LLMTokenUsageDTO | None,
    ) -> None:
        """
        Record one LLMClient.generate() call's duration and (when the
        provider reported it) token usage.

        usage is Optional because LLMResponseDTO.usage itself is --
        not every provider/response guarantees token counts.
        """

        attributes = {
            "provider": provider,
            "model": model,
        }

        self.llm_call_duration.record(
            duration,
            attributes=attributes,
        )

        if usage is not None:
            self.llm_tokens.add(
                usage.prompt_tokens,
                attributes={**attributes, "type": "input"},
            )
            self.llm_tokens.add(
                usage.completion_tokens,
                attributes={**attributes, "type": "output"},
            )

    def record_llm_failover(
        self,
        *,
        primary: str,
        fallback: str,
        reason: str,
        outcome: Literal[
            "attempted", "skipped_context", "skipped_deadline", "skipped_same_provider", "failed"
        ],
    ) -> None:
        """
        Record one call the primary LLM provider couldn't serve.

        "attempted" is recorded when the fallback call starts, so a
        "failed" count (error or deadline reached) is a subset of it, not
        in addition.
        """

        self.llm_failovers.add(
            1,
            attributes={
                "primary": primary,
                "fallback": fallback,
                "reason": reason,
                "outcome": outcome,
            },
        )

    def record_retrieval(self, *, mode: str) -> None:
        """
        Record one hybrid retrieval search and the mode it ran in: full,
        or degraded because a component failed (review R4).
        """

        self.retrieval_searches.add(1, attributes={"mode": mode})

    def record_failover_answer_discarded(
        self,
        *,
        judge: Literal["harmful_content", "groundedness"],
    ) -> None:
        """
        Record an answer from the local failover model that a hosted-only
        judge couldn't check (its provider down), so it was refused or marked
        unverified (review R17: judges deliberately don't fail over).
        """

        self.failover_answers_discarded.add(1, attributes={"judge": judge})

    def record_answer_retry_skipped(
        self,
        *,
        reason: Literal["judge_provider_unavailable", "similarity_unavailable"],
    ) -> None:
        """
        Record an answer the quality gate rejected without retrying: the
        groundedness judge's provider was down (review R17), or the
        embedding model was, so the answer couldn't be scored (review
        G2). A re-asked answer couldn't be checked either.
        """

        self.answer_retries_skipped.add(1, attributes={"reason": reason})

    def record_llm_credential_decrypt_failure(self, *, provider: str) -> None:
        """Record a stored provider key that couldn't be decrypted."""

        self.llm_credential_decrypt_failures.add(1, attributes={"provider": provider})

    def record_token_quota_rejection(
        self,
        *,
        quota: Literal["per_request", "daily", "weekly"],
    ) -> None:
        """Record a chat request refused by a token quota."""

        self.token_quota_rejections.add(1, attributes={"quota": quota})

    def record_token_quota_error(self, *, operation: Literal["read", "write"]) -> None:
        """Record a quota counter read or write that failed (fail-open)."""

        self.token_quota_errors.add(1, attributes={"operation": operation})

    def record_llm_call_token_usage_dropped(
        self, *, reason: Literal["queue_full", "write_failed"], count: int
    ) -> None:
        """Record LLM calls whose token usage was dropped instead of stored."""

        self.llm_call_token_usage_dropped.add(count, attributes={"reason": reason})

    def record_input_screen(
        self,
        *,
        outcome: Literal["allowed", "rejected"],
        layer: Literal["heuristic", "classifier", "fail_closed", "none"],
    ) -> None:
        """Record one screened chat message (review S6)."""

        self.input_screens.add(1, attributes={"outcome": outcome, "layer": layer})

    def record_input_classifier_call(
        self,
        *,
        result: Literal["ok", "error", "timeout"],
    ) -> None:
        """Record one prompt-attack classifier run (review S6)."""

        self.input_classifier_calls.add(1, attributes={"result": result})

    def record_input_classifier_score(self, score: float) -> None:
        """Record one message's prompt-attack classifier score (review S6)."""

        self.input_classifier_score.record(score)

    def record_input_flagged(
        self,
        *,
        action: Literal["monitor", "reject"],
    ) -> None:
        """Record one message that reached the classifier threshold."""

        self.input_flagged.add(1, attributes={"action": action})

    def record_memory_instruction_rejected(
        self,
        *,
        source: Literal["extraction", "api", "prompt"],
    ) -> None:
        """Record one memory refused by the stored-instruction rules."""

        self.memory_instruction_rejected.add(1, attributes={"source": source})

    def record_token_quota_threshold_crossed(
        self,
        *,
        threshold: Literal["0.8"],
        quota_window: Literal["daily", "weekly"],
    ) -> None:
        """Record a turn taking a user's tokens across a fraction of a window's limit."""

        self.token_quota_threshold_crossings.add(
            1, attributes={"threshold": threshold, "quota_window": quota_window}
        )


metrics = ApplicationMetrics()
