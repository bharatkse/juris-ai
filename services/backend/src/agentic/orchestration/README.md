# src/agentic/orchestration/ — Request Lifecycle Coordinator

Verified against the code on 2026-09-23.

## Purpose

`AIOrchestrator` (`orchestrator.py`) owns one chat turn end to end:
authorize → plan → execute → validate → aggregate → guardrail review →
build the response, writing compliance-log events along the way. It
**coordinates and never executes** agents or tools itself; execution is
delegated to `agentic/execution/` (`Executor`), which runs the plan as a
LangGraph graph whose nodes drive `agents/runtime/`.

## Entry points

| Method | Called by | What differs |
|---|---|---|
| `handle(request, action_workflow_service)` | `ChatService.chat()` | Non-streaming; returns one `OrchestratorResponse` |
| `stream(request, action_workflow_service)` | `ChatService.stream_chat()` | Same lifecycle and `Executor.execute()`; nothing is sent until the guardrail verdict, then the reviewed text is streamed in slices (with `chat.provisional_stream`: progress, the PII-redacted draft, and a correction if the checks change it) |
| `resume(...)` | `HitlResumeService` after an approval decision | `Executor.resume()` with the already-run tool result; single guardrail pass, no regenerate loop |
| `run_approved_tool(...)` | `HitlResumeService`, before `resume()` | Delegates to `Executor.run_approved_tool()` (runs the approved gated call with its approval token) |

A turn that pauses for approval (no FINAL answer yet) returns the fixed
text "This needs your approval before I can continue…" with the pending
approval attached, from `handle()`, `stream()` and `resume()` alike.

Schemas: `schemas/request.py` (`OrchestratorRequest`; attachments are
`ToolFileDTO`s; the `Attachment` model there is unused),
`schemas/context.py` (`OrchestrationContext`), `schemas/response.py`
(`OrchestratorResponse`, `OrchestratorStreamChunk`).

## Request flow (`handle()`)

```mermaid
sequenceDiagram
    autonumber
    participant CS as ChatService
    participant O as AIOrchestrator
    participant AZ as AuthorizationService<br/>(application/authorization)
    participant P as ExecutionPlanner<br/>(planning/)
    participant CL as ComplianceLogService
    participant X as Executor<br/>(execution/)
    participant V as ResponseValidator
    participant AG as ResponseAggregator
    participant G as OutputGuardrailService<br/>(guardrails/)

    CS->>O: handle(request)
    O->>AZ: authorize_request(user_id, message)<br/>TF-IDF capability analysis → RBAC check_intent
    O->>P: create_plan(context)
    O->>CL: record_plan_created(intent, mode, step_count)
    loop attempt 1..guardrail_max_regenerate_attempts+1
        O->>X: execute(conversation, plan, context)
        X-->>O: ExecutionResultSchema (state, artifacts, action, approval)
        alt no FINAL/NEED_INPUT agent response
            O-->>CS: generic "wasn't able to complete" response (+ action/approval if any)
        end
        O->>V: validate(agent_responses)
        O->>AG: aggregate(agent_responses)
        O->>CL: record_agent_decision(groundedness, relevance) per response
        O->>G: review(content, evidence_text)
        opt action != NONE
            O->>CL: record_guardrail_fired(...)
        end
        alt BLOCKED (incl. a harmful-content check that couldn't complete) and attempts remain
            Note over O: regenerate with thread_id ":guardrail-retry-N"
        else NONE / FLAGGED / REDACTED / out of attempts
            Note over O: exit loop
        end
    end
    O-->>CS: OrchestratorResponse (content, citations, sources, usage, guardrail, action, approval)
```

A final `BLOCKED` verdict returns a fixed refusal instead of the
generated content. The harmful-content check fails closed: if its own LLM
call fails or times out, the verdict is `BLOCKED`, so the response is
regenerated once (`GUARDRAIL_MAX_REGENERATE_ATTEMPTS=1`) and otherwise
replaced with the refusal; the request itself doesn't fail.

## `stream()` differences

- Nothing is sent until the regenerate loop resolves, so a discarded
  attempt never reaches the client.
- NONE/FLAGGED/REDACTED: the guardrail-reviewed text (redacted, for
  REDACTED) is sent as whitespace-bounded slices, then one empty
  `is_final=True` chunk carries the `OrchestratorResponse`. The streamed
  text is exactly what was reviewed and what `ChatService` persists.
- BLOCKED: one `is_final=True` chunk carries the refusal.
- `chat.turn_lifecycle` on: once the reviewed response is built, one
  `kind="prepared"` chunk carries it before any slice or correction, so
  `ChatService` saves the answer (`complete`, commit #2) before any text of
  it is sent. `ChatService` never forwards it; the SSE protocol is
  unchanged.
- Always: `execute()` runs as a task (`forward_while_running`) and each
  phase sends an `event="progress"` chunk (`phase_chunk()`: `planning`,
  `searching`, `drafting`, `reviewing`), which the route sends as the SSE
  `progress` event, whatever the setting. `response_metadata.intent` is
  `drafting` for a DRAFTING plan.
- `chat.provisional_stream` on (`provisional.py`): progress messages too
  (`status: working`, `phase`); while `execute()` runs, the
  agent runtime's draft (published through `core/stream_events.py` from
  `_gate_final`) is PII-redacted (`OutputGuardrailService.redact_pii()`)
  and sent as `status: provisional` (single-step plans only). At the end,
  if the reviewed text differs from the draft, one `event="correction"`
  chunk replaces it (`reason`: `answer_replaced`, `redacted`, `blocked`,
  `no_answer`; `revising` withdraws a draft before a regenerate attempt).

## Notes

- `authorize_request` runs a TF-IDF capability analysis of the message and,
  when capabilities are found, an RBAC intent check
  (`application/authorization/`). The user's permissions come from the
  database: `users.role` → `roles` → `role_permission_grants`,
  read by `DatabaseRolePermissionProvider`
  (`application/authorization/rbac/roles.py`). A missing or disabled role
  grants nothing. `rbac/policy.py` holds only the agent → tool → action
  permissions. A refused request raises `AuthorizationError` (400) before
  planning; for example, a `reader` asking for a send.
- When execution returns no FINAL/NEED_INPUT agent response, `handle()`,
  `stream()` and `resume()` fall back to a fixed message. If execution
  paused for an approval, that message is the pending-approval text
  ("This needs your approval before I can continue. Review the pending
  request to approve, edit or reject it."), returned together with the
  pending action and approval. Otherwise it is the generic failure
  message.
- The compliance log's `tenant_id` is set to the user id.
