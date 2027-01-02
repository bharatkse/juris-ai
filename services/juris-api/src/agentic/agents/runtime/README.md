# src/agentic/agents/runtime/ — The Agent Turn Loop

Verified against the code on 2026-09-28. This is what runs inside each
LangGraph node (`execution/graph/nodes.py`, `AgentExecutionNode`). Added by
JA-54 / PR #35; it sits **under** `execution/`, not in place of it.

## Components

| File | Class | Role |
|---|---|---|
| `execution.py` | `AgentExecution` | `start()` (loads the agent's `AgentPolicy` from the DB) → `AgentExecutionHandle` |
| `execution.py` | `AgentExecutionHandle` | `reason()`: one bounded reasoning attempt (budgets → `_reason()` → decision validation → decision handling); owns `reasoning_context` |
| `continuation.py` | `AgentContinuationService` | `execute()`: loops TOOL_CALL / DELEGATE → re-reason, gates FINAL through `_gate_final`, pauses gated tools via `interrupt()` |
| `delegation.py` | `DelegatedAgentRunner` | `CollaborationBus` handler for each agent (registered in `wiring/factories/executor.py`): runs a delegated turn like a plan step (`start()` with the target's own policy → `seed_evidence()` → `reason()` → `execute()`) and returns its `AgentContinuationResult`; only a verified FINAL answer reaches the delegating agent. Delegation is disabled by policy |
| `decision_metrics.py` | `record_rejection()` | Decision-rejection measurement (review M1): counts each rejected decision by cause and logs it (names only) |
| `retry.py` | `RetryClassifier` | Which reasoning exceptions are retryable: only `ClientInvalidResponseError` (empty or schema-invalid model output), from `build_retry_classifier()` in `wiring/factories/executor.py` |
| `lifecycle/lifecycle.py` | `AgentLifecycle` | Budget checks + state transitions (`complete`, `fail`, `partial`, `user_input_required`) |
| `lifecycle/budget.py` | `AgentExecutionBudget` | Limits: 10 iterations, 20 tool calls, 5 hops, 30 steps, 120 s, repeated action 2, no-progress 2, rejected decisions 2 (`max_rejected_decisions`: invalid or policy-denied decisions the model may correct), plus record-count and size caps |
| `lifecycle/guard.py` | `BudgetGuard` | Per-limit checks returning `BudgetCheckResult` |
| `lifecycle/loop_breaker.py` | `LoopBreaker` | Repeated-action and no-progress detection |
| `lifecycle/termination.py`, `lifecycle/state.py` | `TerminationReason`, `AgentExecutionStatus`, `AgentTerminator`, `AgentState` | Why and how a turn ended |

## One reasoning attempt (`AgentExecutionHandle.reason()`)

```mermaid
flowchart TD
    S[reason] --> B1{"begin_step / begin_iteration<br/>budget ok?"}
    B1 -->|no| PART[partial result]
    B1 -->|yes| R["agent._reason(request, reasoning_context)<br/>structured AgentDecision,<br/>under deadline_within(turn time left)"]
    R -->|exception| RC{"RetryClassifier.is_retryable?<br/>(unusable output only)"}
    RC -->|"yes, attempts left, and backoff +<br/>min_attempt_seconds fit the time left"| BO["sleep(backoff)"] --> R
    RC -->|no| FAILR[FAILED]
    R --> V{"AgentDecisionValidator.validate()"}
    V -->|invalid| CV{"correction budget left?<br/>(max_rejected_decisions)"}
    CV -->|yes| FBV["add the reason to reasoning_context"] --> R
    CV -->|no| FAILV["FAILED_VALIDATION"]
    V -->|valid| D{decision_type}
    D -->|FINAL| F["set_partial_response(final_response)<br/>COMPLETED"]
    D -->|NEED_INPUT| NI[user_input_required]
    D -->|FAIL| FL[FAILED]
    D -->|TOOL_CALL| P{"AgentPolicyGuard.check_tool()"}
    P -->|denied| CP{"correction budget left?"}
    CP -->|yes| FBP["add 'not available; available tools: …'"] --> R
    CP -->|no| FP["FAILED_POLICY"]
    P -->|allowed| ACT["action: TOOL_CALL,<br/>or SEND if tool in GATED_TOOLS<br/>record_action → loop breaker"]
    D -->|DELEGATE| PD{"AgentPolicyGuard.check_delegation()"}
```

## The continuation loop (`AgentContinuationService.execute()`)

```mermaid
sequenceDiagram
    autonumber
    participant N as AgentExecutionNode
    participant C as AgentContinuationService
    participant H as AgentExecutionHandle
    participant T as ToolExecutionService
    participant E as AnswerEvaluator

    N->>H: reason()
    N->>C: execute(handle, initial_result)
    loop while the decision is TOOL_CALL or DELEGATE
        alt action SEND (email_send/slack_post)
            C->>C: _execute_gated_tool → check_parameters, already sent this turn?<br/>(then a note instead of a card), LangGraph interrupt()<br/>(graph pauses; after approval HitlResumeService runs the tool,<br/>then the replayed node receives its result)
        else TOOL_CALL
            C->>T: execute(tool_name, parameters) as a saved_step (replay-safe)
            T-->>C: ToolResult
            alt outcome unknown (sent, never answered)
                C-->>N: PARTIAL OUTCOME_UNKNOWN with a fixed message; no further reasoning, no retry
            else tool failed
                C->>H: add the sanitized error to reasoning_context and reason() again,<br/>unless the same failure repeats (no-progress) or a reviewer rejected it
                C-->>N: FAILED_TOOL (only then)
            end
        end
        C->>H: extend_reasoning_context(ToolResult → RetrievedContentDTO)
        C->>C: record_progress (no-progress breaker)
        C->>H: reason()
    end
    alt decision FINAL
        C->>E: evaluate(question, answer, evidence) as a saved step
        alt embedding similarity unavailable (checked first)
            C-->>N: no retry: answer replaced with UNVERIFIED_ANSWER_MESSAGE<br/>(QUALITY_GATE_EXHAUSTED, verified=False)
        else sufficient
            C-->>N: accept + AnswerEvaluationSummary
        else groundedness judge's provider down
            C-->>N: no retry: answer replaced with UNVERIFIED_ANSWER_MESSAGE<br/>(QUALITY_GATE_EXHAUSTED, verified=False)
        else no evidence at all
            C->>T: one corrective "retriever" call (policy-checked)
            C-->>N: still none: answer replaced with NO_SOURCES_ANSWER_MESSAGE<br/>(NO_EVIDENCE, verified=False)
        else groundedness/relevance failed, budget ok
            C->>T: forced TOOL_CALL "retriever" (policy-checked)
            C->>H: reason() again
        else other failure, budget ok
            C->>H: add evaluator feedback to context, reason() again
        else step budget exhausted, or the retry ended the execution
            C-->>N: answer replaced with UNVERIFIED_ANSWER_MESSAGE<br/>(QUALITY_GATE_EXHAUSTED, verified=False); never re-gated
        end
    end
```

Before the first `reason()`, `AgentExecutionNode` calls
`AgentContinuationService.seed_evidence()`: a policy-checked `retriever`
call for the user's latest question, added to `reasoning_context` next to
any parsed attachments. A replaced answer surfaces as
`answer_verified=False` in the response metadata. The seed also sets
`handle.evidence_coverage`: `miss` when nothing was found or the
coverage judge says the passages don't address the question (the
passages are then not recorded as evidence; `LIBRARY_MISS_NOTE` is added
as a runtime note). The agent still reasons; on a miss `_gate_final`
gates its FINAL as general knowledge (`_gate_general_knowledge_final()`:
`answer_basis` `GENERAL_KNOWLEDGE`, no label in the text (any the model
wrote is stripped), no citation marks, relevance at
least `min_relevance`) or replaces it with `NO_SOURCES_ANSWER_MESSAGE`
(NO_EVIDENCE), without a corrective retrieval. After
`NO_EVIDENCE_TOOL_STEPS` consecutive empty searches the loop calls
`answer_without_library()`: one draft (`handle.write_answer()`,
same step, iteration and clock budgets) gated the same way and accepted
with `handle.accept_final()` (lifecycle COMPLETED).

A drafting step (the plan's DRAFTING intent, carried in
`AgentRequestDTO.metadata["intent"]`) with no uploads skips the decision
loop: `AgentExecutionNode` calls `draft_document()` (`drafts_directly()`).
It runs `seed_evidence()` (nothing when RAG is off), then
`answer_without_library(reference=...)` with the drafting prompt: passages
the seed search kept go to the draft as a USER `<retrieved_context>` block
(`fit_to_budget`) and make the answer `answer_basis` `LIBRARY`. Its gate
(`_gate_general_knowledge(drafting=True)`) doesn't read the document's own
clause/section numbers as citations (`_DRAFT_CITATION_PATTERN`) and checks
every Act it names against `data/indian_statutes.json` (`statutes.py`
`check_statutes()`: unknown Act, wrong year, section out of range). A
statute rejection is redrafted once with `retry_reference()` as a USER
`<statute_check>` block; a second rejection is `NO_SOURCES_ANSWER_MESSAGE`.
A drafting FINAL reached through the decision loop (delegation) is gated
the same way, without the retry.

Before the gate scores an answer, `_rewrite_if_cut_off()` checks whether it
stopped early (`evaluation/cut_off.py`). A flagged answer is rewritten at most
once per execution (`handle.rewrite_answer()`), as plain text through
`write_answer()`, and only while there is time for the call and the checks. A
rewrite that fails or doesn't fit keeps the first answer. What is still flagged
afterwards is `handle.cut_off_signals`: any signal but `short_list` makes the
answer `incomplete`, and `short_list` alone `list_may_be_short`. An incomplete
answer still goes through the gate, so an ungrounded one is still replaced.
`operation=answer_cut_off` logs the signal, model and finish reason, never the
text.

Terminal states (COMPLETED, PARTIAL, FAILED, CANCELLED) are mutually
exclusive and idempotent (`AgentTerminator`); the only change allowed
after one is the answer gate relabelling a PARTIAL reason with
QUALITY_GATE_EXHAUSTED or NO_EVIDENCE. An accepted FINAL calls
`complete()`. Every `TerminationReason` has a user-facing sentence
(`TERMINATION_MESSAGES`); a FAILED_LLM names the cause (provider limit,
rate limit, timeout, outage) via `llm_failure_message()`.

`reason()` runs `_reason()` inside `deadline_within()` (`core/deadline.py`)
set to the turn's remaining `max_execution_time_seconds`; the graph
timeout sets an outer deadline around the whole graph. The agent's LLM
client reads it: when the agents' client is a `FailoverLLMClient`
(`LLM_LOCAL=ollama`), a fallback call is skipped when too little time is
left and cancelled at the deadline.


## Decision measurement (review M1)

Counts only; no prompt, answer or parameter value is recorded.

| Metric | Labels | Recorded in |
|---|---|---|
| `juris_ai_agent_decisions_total` | `agent`, `decision_type` | `reason()`, every decision the model returns |
| `juris_ai_agent_rejected_decisions_total` | `agent`, `cause` | `invalid_decision` (validator), `policy_denied_unlisted` / `policy_denied_listed` (a tool outside / inside the agent's catalog that the policy denied), `parse_failure` (`ClientInvalidResponseError`), `output_truncated` (`ClientOutputTruncatedError`: cut off at `max_tokens`, not retried), `tool_params_rejected` (continuation, from `ToolExecutionService`'s `rejected_parameters`); `planner_argument` is counted in addition when the rejected tool or parameter name appears in the plan step's `arguments` |
| `juris_ai_agent_executions_total`, `juris_ai_agent_execution_tool_calls`, `juris_ai_agent_execution_llm_calls` | `agent` (+ `termination`) | `AgentExecutionNode`, once per plan step (`handle.record_execution_metrics()`) |
| `juris_ai_orchestration_fallbacks_total` | `reason` | the orchestrator's generic fallback answer |

Each rejection is also one `Agent decision rejected.` log line: agent,
execution ID, attempt, cause, tool name (if it looks like a name),
rejected parameter names and the planner flag.

`scripts/python/eval_agent_decisions.py` runs the golden questions through
the full agent path with Groq getting the plain decision schema (arm A) or
the enum one (arm B, `GROQ_SEND_RESPONSE_SCHEMA=true`), within a token
budget, and `--compare` turns the two summaries into the A20, A19 and
A17 part 2 verdicts.
---

Known architecture and security gaps are tracked privately by the maintainers.
