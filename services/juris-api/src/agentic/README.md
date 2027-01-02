# src/agentic/ — Planning, Orchestration, Execution, Agents, Tools

This file documents the real current architecture in depth, with
diagrams, for someone debugging a production issue six months from
now.

## Module map

Every component below has its own `README.md` (workflow diagram, verified 2026-09-23) and `CLAUDE.md` (rules, gotchas, scoped test command).

| Path | Responsibility | Docs |
|---|---|---|
| `planning/` | Intent analysis, `ExecutionPlanDTO` generation (template-based or LLM-based) | [README](planning/README.md) |
| `orchestration/` | `AIOrchestrator` — coordinates the request lifecycle; never executes agents/tools itself | [README](orchestration/README.md) |
| `execution/` | `Executor`, LangGraph graph construction/compilation, execution state/memory, response aggregation | [README](execution/README.md) |
| `agents/` | Domain reasoning (`LegalAgent`, `ContractAgent`), prompt building, token budgeting, agent runtime (lifecycle, continuation) | [README](agents/README.md), [runtime/](agents/runtime/README.md) |
| `evaluation/` | `AnswerEvaluator` + `AnswerQualityPolicy` — post-hoc answer quality gating (groundedness/relevance/correctness/citations) | [README](evaluation/README.md) |
| `guardrails/` | `OutputGuardrailService` — reviews the final aggregated response for harmful content and PII, and treats a harmful-content check that can't complete as harmful; called once by `AIOrchestrator` (`handle()`/`resume()`) after aggregation, right before the response is built. | [README](guardrails/README.md) |
| `policy/` | `AgentPolicyProvider`/`AgentPolicyGuard`/`ToolPermissionGuard` — what tools an agent may call | [README](policy/README.md) |
| `registry/` | Agent and tool lookup by name | [README](registry/README.md) |
| `tools/` | External actions: retrieval, web search, case-law search, document parsing, messaging | [README](tools/README.md) |
| `collaboration/` | `CollaborationBus` — mediated agent-to-agent messaging (DELEGATE decisions). Delegation is disabled by default: `AgentPolicyGuard.check_delegation()` requires `allow_delegation`, which no agent policy grants. | [README](collaboration/README.md) |
| `decisions/` | `AgentDecision`/`AgentDecisionType` schemas + validator — the structured contract an agent's LLM call must return | [README](decisions/README.md) |

## Request lifecycle (real, graph-based path)

This is the path every real chat request takes.

Each agent step starts with a retriever call for the user's question
(`AgentContinuationService.seed_evidence()`), so the agent reasons over
retrieved sources. An answer that can't be checked against evidence, or
that fails the answer-quality gate with no budget left to improve it, is
replaced with a fixed "no sources" / "couldn't verify" answer and marked
`answer_verified=False`.

When the seed retrieval finds nothing above `rag_min_rerank_score`, or
the evidence-coverage judge (`evaluation/evidence_coverage.py`) says the
passages don't address the question, the agent still reasons (a
greeting or a tool request needs no library), with a runtime note that
the library has nothing on it. Its FINAL is then gated as general
knowledge in `_gate_final`: citing nothing, relevant to the question,
and marked `answer_basis=general_knowledge` (no label in the text;
clients show one), else the "no sources"
answer; no corrective retrieval. Inside the loop,
`NO_EVIDENCE_TOOL_STEPS` (default 2) consecutive empty searches stop
searching: `answer_without_library()` drafts one general-knowledge answer, gated
the same way. An answer that stopped early is rewritten once, then marked
`completeness=incomplete` (`evaluation/cut_off.py`). `AIOrchestrator` logs one `turn_timing`
line per turn (authorize, plan, execute, validate, aggregate,
guardrails) and sets the same numbers on the orchestration span.

```mermaid
flowchart TD
    REQ[ChatService] --> ORCH["AIOrchestrator.handle()<br/>(orchestration/orchestrator.py)"]
    ORCH -->|1. authorize| AUTH[AuthorizationService]
    ORCH -->|2. plan| PLAN["ExecutionPlanner -> LLMPlanGenerator<br/>(planning/llm_planner.py)<br/>temperature=0.0 (STRUCTURED_DECISION)<br/>llm.routing role (default local),<br/>Groq failover"]
    PLAN --> EXECUTOR["Executor.execute()<br/>(execution/executor.py)"]
    EXECUTOR --> SESSION["ExecutionSession<br/>-> ExecutionGraphFactory.create()"]
    SESSION --> GRAPH["Compiled LangGraph<br/>(execution/graph/builder.py)<br/>topology derived from step.depends_on"]
    GRAPH --> NODE["AgentExecutionNode<br/>(execution/graph/nodes.py)"]
    NODE --> AEXEC["AgentExecution.start()<br/>(agents/runtime/execution.py)<br/>resolves AgentPolicy via AccessPolicyProvider"]
    AEXEC --> AGENT["BaseAgent._reason()<br/>(LegalAgent / ContractAgent)<br/>structured AgentDecision, STRUCTURED_DECISION"]
    AGENT --> DECISION{AgentDecision}
    DECISION -->|TOOL_CALL| GUARD["AgentPolicyGuard.check_tool()"]
    GUARD -->|allowed| TOOLREG["Tool Registry -> Tool.execute()"]
    GUARD -->|denied| FAILPOLICY["reason fed back, re-asked once;<br/>then FAILED_POLICY"]
    TOOLREG --> CONT["AgentContinuationService<br/>(agents/runtime/continuation.py)<br/>feeds result back, re-reasons"]
    CONT --> AGENT
    DECISION -->|DELEGATE| BUS["CollaborationBus.send()<br/>(only if policy allows delegation)"]
    BUS --> RUNNER["DelegatedAgentRunner<br/>(agents/runtime/delegation.py)<br/>runs the target's whole turn"]
    RUNNER --> CONT
    DECISION -->|FINAL| GATE["_gate_final()<br/>AnswerQualityPolicy check<br/>(see sequence diagram below)"]
    GATE --> MAPPER["AgentResponseMapper.map()<br/>(execution/aggregation/mapper.py)<br/>builds citations/sources from reasoning_context"]
    MAPPER --> EXECUTOR
    EXECUTOR -->|ExecutionResultSchema| VALIDATOR["ResponseValidator<br/>(called by AIOrchestrator)"]
    VALIDATOR --> AGG["ResponseAggregator<br/>(execution/aggregation/response.py, called by AIOrchestrator)"]
    AGG --> GR["OutputGuardrailService.review()"]
    GR --> ORCH
    ORCH --> REQ
```

## FINAL-decision quality gate

`AgentContinuationService._gate_final()` evaluates every proposed
FINAL answer before accepting it. The two branches below are the only
two remedies the code has — which one runs depends on *which* quality
check failed.

```mermaid
sequenceDiagram
    participant Agent
    participant Continuation as AgentContinuationService
    participant Evaluator as AnswerEvaluator
    participant Policy as AnswerQualityPolicy
    participant Guard as AgentPolicyGuard
    participant Tool as retriever Tool

    Agent->>Continuation: FINAL decision (answer)
    Continuation->>Evaluator: evaluate(question, answer, evidence)
    Evaluator-->>Continuation: groundedness, relevance,<br/>completeness, correctness
    Continuation->>Policy: is_sufficient(evaluation)

    alt sufficient (groundedness/relevance hard gates pass;<br/>completeness advisory-only)
        Policy-->>Continuation: True
        Continuation-->>Agent: accept FINAL, build response
    else groundedness or relevance failed
        Policy-->>Continuation: False
        Continuation->>Guard: check_tool(policy, "retriever")
        Note over Guard: same check an LLM-proposed<br/>TOOL_CALL gets
        alt allowed
            Guard-->>Continuation: allowed
            Continuation->>Tool: execute(query, top_k=8)
            Tool-->>Continuation: fresh evidence
            Continuation->>Agent: re-reason with new evidence
        else denied or tool unavailable
            Guard-->>Continuation: denied
            Continuation->>Agent: weak re-ask (feedback note,<br/>no new evidence)
        end
    else only correctness or citation failed
        Policy-->>Continuation: False
        Note over Continuation: more retrieval isn't the right<br/>remedy for these -- no retry loop
        Continuation->>Agent: weak re-ask (feedback note,<br/>no new evidence)
    end
```

Corrective retrieval (`CORRECTIVE_RETRIEVAL_TOP_K = 8`, broader than a
normal `retriever` call's default `top_k=5`) is not part of the original
design and does not appear in `docs/architecture/overview.md`'s
diagrams.

## Rate limiting and token quotas

Enforced per-user, via FastAPI dependency (not ASGI middleware —
middleware runs before auth resolves a user). Both `/chat` and
`/chat/stream` carry the same `enforce_usage_limits` dependency.

```mermaid
sequenceDiagram
    participant Client
    participant Endpoint as POST /chat
    participant Dep as enforce_usage_limits
    participant Rate as RequestRateLimiter
    participant Quota as TokenQuotaService
    participant DB as Postgres
    participant Chat as ChatService
    participant LLM as LLMClient.generate()
    participant Rec as TokenUsageRecorder

    Client->>Endpoint: request (+ JWT)
    Endpoint->>Dep: Depends(get_current_user) then Depends(enforce_usage_limits)
    Dep->>Rate: check(user_id)
    Rate->>DB: user_request_rate_counters upsert (minute), commit
    alt count > RATE_LIMIT_REQUESTS_PER_MINUTE
        Rate-->>Endpoint: raise RateLimitExceededError (429)
    else
        Dep->>Quota: check(user_id, roles)
        Quota->>DB: user_token_quota_usage (today, this week), own session
        alt a window's limit used up
            Quota-->>Endpoint: raise UsageLimitReachedError (429, Retry-After)
        else within limits (or counters unreadable: fail-open)
            Quota-->>Dep: QuotaStatus (the turn-start read)
            Endpoint->>Chat: chat(..., quota)
            loop every LLM call of the turn
                Chat->>LLM: (via the orchestrator)
                LLM->>Rec: record(call) — put on a queue, never blocks
            end
            Rec->>DB: batch (~1 s): llm_call_token_usage rows, then<br/>the counted tokens added to user_token_quota_usage
            Chat-->>Endpoint: response + usage_warning (turn-start read<br/>+ this turn's counted tokens, >= 80%)
            Endpoint-->>Client: 200
        end
    end
```

**`/chat/stream` note**: the dependency runs identically for both
endpoints, so a request that would be blocked is blocked before either
path starts. The `usage_warning` goes in the `complete` event's metadata.

**Where `result.usage` comes from**: every `LLMClient.generate()` call
adds its provider-reported token counts to a per-request meter
(`core/usage.py`, a `ContextVar` like `core/deadline.py`; asyncio tasks
and LangGraph nodes share the scope's meter). `AIOrchestrator.handle()`,
`stream()` and `resume()` each open one scope and set the response's
`usage` from it: planner, agents (including a failover call, counted once
under the fallback's provider), answer evaluation and the guardrail
judge. It isn't summed from agent responses.

**Recorded per call, however the request ends** (review R19): each
`LLMClient.generate()`/`stream()` call, ok or failed, reports one
`LLMCallTokenUsageDTO` (`core/token_usage.py`) to the sink `main.py`
installs, `TokenUsageRecorder`
(`adapters/persistence/token_usage_recorder.py`), with the user,
conversation and request id from the request context. So a turn that
returns, raises, is refused by the per-request quota or is cancelled by a
client disconnecting has already recorded the calls it made. The recorder
writes in batches on its own sessions (rows first, then the quota
counters, committed separately) and flushes what is queued on shutdown;
a full queue or failed write is dropped with a metric, never an error. A
resumed turn binds the original turn's request id (`RequestContext.turn_id`),
so its calls add to that query. Conversation summarization is recorded
too (it runs inside the request). Only calls to a provider other than `local` (`core/quota.py`)
made for a user count toward the daily and weekly quotas;
the meter keeps that share (`UsageMeter.quota_tokens`)
for the turn-end warning, which `ChatService` computes from the
turn-start read without a second read. The background memory-extraction
call runs in a task that inherits the request context, so it is recorded
on the same turn and counts like the others, but after that turn's
warning was computed (the next turn's check sees it).

**Per-request token quota** (`TOKEN_QUOTA_PER_REQUEST`): the same
meter caps one request. `ChatService` sets the quota from
`TokenQuotaService.request_token_quota()` (`core.usage.request_token_quota()`)
around summarization and `handle()`/`stream()`; every scope opened inside
draws on that one request budget (a later scope starts from what the
earlier ones spent, and a refusal in one refuses the rest), with
the tokenizer estimate (`agents/prompts/token_budget.py`
`estimate_tokens`). `LLMClient.generate()` checks each call before it is
made: tokens used so far plus the estimated prompt must fit, or the call
raises `RequestTokenQuotaExceededError` and never reaches the provider.
Wherever it is caught (the agent runtime turns it into a failed step),
the orchestrator re-raises it at the end of the turn, before any answer
is sent; the calls already made are recorded like any others, and
`ChatService` re-raises (413). A resumed turn has no quota (nothing sets one).

## Tool authorization

Which tools an agent may use is in the access policy, `packages/authz`
([`policy.yaml`](../../../../packages/authz/src/juris_authz/policy.yaml)), the one
source for the API and the MCP gateway. `AccessPolicyProvider`
(`policy/agent_policy.py`) asks it for the agent and the user of the current
request, so a changed role or flag applies to the next request:

- `legal`: `retriever`, `case_law_search` (+ `web_research` if enabled, see below)
- `contract`: `retriever`, `library_lookup`

`case_law_search` also searches the public web, whether or not `web_research` is
enabled.

**`web_research` feature flag**: `settings.agent_policy
.ENABLE_WEB_RESEARCH_FOR_LEGAL` (default `False`, env var
`ENABLE_WEB_RESEARCH_FOR_LEGAL`, `config/agent_policy.py`) gates
whether the `legal` agent may use `web_research`. Off by default deliberately:
it's a broad, open-internet capability with no production track record. Flip it
once `web_research` has been observed under real traffic.

**Messaging feature flag**: `settings.agent_policy
.ENABLE_MESSAGING_TOOLS` (default `False`, env var
`ENABLE_MESSAGING_TOOLS`, `config/agent_policy.py`) adds
`MESSAGING_TOOLS` (`email`, `email_send`, `slack`, `slack_post`) to both
the `legal` and `contract` default policies. The read tools (`email`,
`slack`) run directly. The send tools (`email_send`, `slack_post`) are
in `GATED_TOOLS`, so every call pauses for the user's approval. They
also need a role that grants `send` (the default `member` role does;
`reader` doesn't). The flag alone doesn't make the tools work:
`MCP_GMAIL_SERVER_URL` / `MCP_SLACK_SERVER_URL` (`config/llm.py`) must
point at the messaging MCP servers, or `MCP_GATEWAY_ROUTES` must send them
through the MCP gateway (`services/mcp-gateway`). Otherwise every call fails cleanly
with "unknown MCP server".

This is a first-cut seed, not derived from a specification — treat it
as a starting point to adjust, not a settled design.

### No second card for a sent message

Before it pauses, `_execute_gated_tool()` checks whether this turn already
made the same call: same tool, same canonical arguments (`core/utils/
canonical_json.py`), compared with what the agent drafted and with what was
sent after the user's edits. If so, the agent is told that it was sent and
to finish its answer, and no approval is created. The check reads the stored
actions (`application/services/sent_calls.py`), so it holds after a resume
or a restart. A turn is one user message (one `thread_id`): asking again in
a new message proposes it again, as does a rejected, refused or unsent
one, or another recipient or text. A reworded duplicate is not caught.

If the saved decision of a paused step is missing (below) and the model writes a
different message, a stricter check applies: after a send, or a possible send,
with the same tool to the same recipient in this turn, no card is shown. The step
ends and the user is told what was sent, or may have been
(`_already_sent_to_recipient()`). Recipients are compared without case, spaces,
display names and order, cc and bcc included (`tools/messaging/recipients.py`).

### Gated-tool replay safety

`AgentContinuationService._execute_gated_tool()` (`agents/runtime/
continuation.py`) pauses a `GATED_TOOLS` (`email_send`, `slack_post`) `TOOL_CALL`
via LangGraph's `interrupt()` instead of executing it. LangGraph
replays the *whole* node function from the top on resume, including
any tool call that ran earlier in the same turn — `_execute_tool()`'s
real invocation, and each decision of the model, is a `saved_step()`
(`agents/runtime/replay.py`, a `langgraph.func.task`), which checkpoints its
result the first time it runs, before the approval card can appear; a replay
returns that result instead of calling the tool or the model again. A saved
decision is not a permission: role, agent, flag, approval, limits and switches
are checked when the message is sent. It holds recipients and text, so it is
deleted with the chat and never logged. Also saved is what else decides which
way the step goes: whether there is a library, the runtime's own searches, the
coverage verdict, the rewrite of a cut-off answer and the quality scores. An
answer rejected before the pause therefore stays rejected, and the resume gets to
the approved message. The turn's state says which steps it saves
(`SAVED_STEPS`): a turn paused by an older release goes on with the ones it has. Verified live against the real
Postgres checkpointer: an ungated tool (`retriever`) called before a
gated one in the same turn executes exactly once across a full
pause/resume cycle, not twice.

The approved call itself runs outside the graph, before it resumes:
`HitlResumeService` runs it through `Executor.run_approved_tool()` with
the approved (or edited) parameters and commits its result on the
`AgentAction` first. A retried resume (`POST /approvals/{id}/resume`,
below) reuses that stored result, so a send is never repeated (a call that
was not sent stores no result and leaves the graph paused, so the retry
sends it); and a
thread whose graph already finished returns its final state unchanged
on resume.

The answer may still leave the message out: the gate or a guardrail can replace
it, or the step can end early. The steps therefore return the calls their answer
reports (`reported_calls`: the agent answered knowing the outcome, or a fixed
text says it), and `HitlResumeService` puts a fixed sentence before the answer for
an approved call that isn't among them, from its stored outcome (`sent` or
`unknown` only). If the resume fails, the sentence is a message of its own; the
action is marked, so a retry doesn't repeat it. The subject in it is untrusted:
`tools/messaging/describe.py` makes it one plain line and redacts it like an
answer. In later turns the model also gets a note of each such send, read from the
stored actions (`application/services/send_notes.py`), unless the history has the
sentence. The user doesn't see the note.

An answer reaches only the proposal it was given for: the action's ID, its
number in the step (`agent_actions.proposal_number`) and a hash of its tool and
arguments must all match. If they don't, nothing is sent and the turn pauses for
a new card.

`@task` itself raises outside an active LangGraph runnable context, so
`saved_step()` falls back to doing the work directly when there is none (checked via LangGraph's
`var_child_runnable_config` contextvar, non-raising) — this is what
keeps `AgentContinuationService` unit-testable in isolation (constructed
directly and called without a compiled graph), the pattern this
module's own test suite relies on.

`_delegate()` is not wrapped in the same `@task` pattern: delegation is
disabled by default (no agent policy grants `allow_delegation`), and
`CollaborationBus.send()` returns a bare `object` with no serialization
contract to checkpoint. The delegated target's own tool calls do run
through `_execute_tool()`, so each is checkpointed individually, but its
reasoning re-runs on a replay. Wrap `_delegate()` the same way if
delegation is enabled.

### Approval decisions

A paused gated call becomes an `Approval` owned by the user whose request
produced it (`Approval.requested_by`, set by `ActionWorkflowService` via
`ApprovalLifecycleService.create()`). Only that user can decide it:
`ApprovalLifecycleService` checks ownership before looking at the
approval's expiry or status, and any other authenticated user receives
HTTP 403 (`ApprovalForbiddenError`) with the approval left unchanged.

What they decide on is the message itself, which `ApprovalDraftService`
(`application/services/approval_draft.py`) gives to its owner only. Approve and
edit carry the draft's fingerprint (`create_draft_fingerprint`): approval,
action, tool, server and every field. It is worked out again in the transaction
that records the decision, and another or none is refused
(`APPROVAL_DRAFT_CHANGED`, or 422) with the approval still waiting. An edit is
checked by the tool's own rules before it is saved (`APPROVAL_DRAFT_INVALID`).

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (authenticated user)
    participant API as POST /api/v1/approvals/:approval_id
    participant ALSO as ApprovalLifecycleService
    participant HR as HitlResumeService
    participant X as Executor

    C->>API: decision (approve / reject / edit)
    API->>ALSO: process(approval_id, request, user_id)
    ALSO->>ALSO: load Approval; requested_by == user_id?
    alt not the requester
        ALSO-->>API: ApprovalForbiddenError
        API-->>C: 403
    else requester
        ALSO->>ALSO: expired? (commit EXPIRED, 410) still WAITING? (else 409)<br/>approve/edit: the draft's fingerprint matches? (else 409)<br/>then save the decision only if still WAITING (conditional UPDATE; lost: 409)<br/>+ compliance log and commit
        ALSO-->>API: ApprovalResponseDTO
        API->>HR: resume_after_decision(approval_id, agent_action_id, decision_type, roles, edited_payload)
        HR->>X: approve/edit: run_approved_tool(approved draft, token=approval_id),<br/>result committed on the AgentAction; reject: nothing runs
        HR->>X: resume(thread_id, tool_result) -> the paused graph continues
        HR-->>API: HitlResumeResult: status (completed / failed / in_progress),<br/>send_outcome, can_retry,<br/>usage_warning (quota read before the run + the run's counted tokens; no quota check)
        API-->>C: 200 + decision + resume_status + send_outcome + usage_warning
    end
```

A decided approval whose resume didn't finish (it failed, or the server
stopped before it completed) is retried by its requester with
`POST /api/v1/approvals/{approval_id}/resume`: 403 for anyone else, 409
if it isn't decided, has already been resumed, or another request is
resuming it. The retry reuses a stored tool result instead of running the
call again.

Every resume (the decision's or a retry) first claims the `AgentAction`
with one conditional `UPDATE` to `EXECUTING`, committed at once
(`AgentActionRepository.claim_resume()`). Only the request that wins runs
the call and resumes the graph; an overlapping one gets `resume_status`
`in_progress` (decision) or 409 (retry), in any worker. The `UPDATE`
accepts only:

- a send that provably never started, within `HITL_SEND_WINDOW_HOURS`
  (default 24) of the decision (later: 409 `APPROVAL_SEND_EXPIRED`);
- an action whose tool result is stored, so nothing is sent: the resume
  `FAILED`, or it stopped `HITL_RESUME_STALE_SECONDS` (default 600) ago.
  A rejection, which sends nothing either, likewise.

A claim that will send takes a place under the
[send limits](../../docs/configuration.md#send-limits) in the same transaction, or
is undone and answered with `not_sent` and the reason.

And only while the conversation isn't deleted. The claim locks the
conversation row first (`FOR SHARE`), so a delete that overlaps either wins,
and nothing is sent, or finds the send already started. Deciding is refused
the same way (409 `APPROVAL_CONVERSATION_DELETED`).

So the committed claim marks the send as started. An action left
`EXECUTING` without a result may have been sent: it shows as `sending`,
then `unknown`, and is never claimed again (409
`APPROVAL_OUTCOME_UNKNOWN`). A result that arrives late is still stored.
`send_outcome` and `can_retry` are worked out from the two rows when they
are read (`application/services/approval_state.py`), not stored on the
message.

Before a *fresh* approved call runs (on the first resume or a retry),
`HitlResumeService` re-checks the user's current permission
(`AuthorizationService.authorize_action`, roles are DB data and may have
changed since the approval). If it's refused, nothing is sent: a failed
`PermissionDenied` result is stored and handed to the agent, and a later
retry is refused (409). Reusing a stored result isn't re-checked -- that
call already ran.

```mermaid
sequenceDiagram
    participant C as Client
    participant HR as HitlResumeService
    C->>HR: retry (owner only)
    HR->>HR: can_retry? (else 409: not allowed, in progress, outcome unknown or send expired)
    HR->>HR: resume_after_decision: claim (lost: 409), stored tool result reused
    HR-->>C: 200 + resume_status + send_outcome + usage_warning
```

The decision is committed before `HitlResumeService` runs, so nothing
that happens during resume can undo it. A resume failure rolls back
only the resume's own writes, marks the `AgentAction` `FAILED` (with
the error type in `result`) in a separate commit, and is reported as
`resume_status: failed`; nothing retries it automatically -- the
requester retries it with the endpoint above. A failure after the
approved call ran keeps its stored result on the `AgentAction`.

`get()` and `validate()` apply the same ownership check when called with
a `user_id`.

Only one decision is ever recorded. `ApprovalRepository.save_decision()`
writes it with one conditional `UPDATE ... WHERE status = 'waiting'
RETURNING`, so of two concurrent decisions (approve and reject from two
tabs, in any workers) the second finds no waiting row: it gets 409
`APPROVAL_ALREADY_DECIDED` with `details.current_status`, writes no
compliance record and resumes nothing. Only a recorded approve or edit
runs the call.

## Temperature / determinism conventions

Every LLM call in this package resolves its sampling config through
`core.dto.inference.InferencePolicy.resolve(task, ...)` rather than
leaving a provider default in place. (`LLMTask.FACTUAL_ANSWER`, 0.2, is
still defined and still declared as the agents' `inference_task`, but no
agent call uses it since the separate streamed answer generation was
removed.)

| Call site | `LLMTask` | Temperature | Why |
|---|---|---|---|
| Planning (`planning/llm_planner.py`) | `STRUCTURED_DECISION` | `0.0` | Produces a structured `ExecutionPlanDTO` consumed programmatically — no reason for run-to-run variance. |
| Agent decisions, including the FINAL answer text (`agents/base.py._reason()`) | `STRUCTURED_DECISION` | `0.0` | Same reasoning — a `TOOL_CALL`/`FINAL` decision is a structured contract. The FINAL answer is a field of that decision; there is no separate answer generation. |
| Conversation summarization (`application/services/conversation_summarization.py`) | `SUMMARIZATION` | `0.3` | Low but non-zero; consistency matters more than creativity, but summarizing prose isn't a structured decision either. |
| LLM-as-judge — faithfulness/relevancy/context precision-recall (`wiring/factories/evaluation.py::build_llm_judge`) | *(none — direct `LLMInferenceConfig`)* | `0.0` | **Fixed this session** — previously had no inference config at all, silently defaulting to an ambient `0.2`. Judge calls must be reproducible for `AnswerQualityPolicy`'s empirically calibrated thresholds (`agentic/evaluation/answer.py`) to keep meaning anything over time. |

Everything routes through `InferencePolicy` deliberately: it's the one
place a task's sampling intent is declared, instead of relying on
whatever a provider or dataclass default happens to be.

## `/chat/stream` implementation

`AIOrchestrator.stream()`
(`orchestration/orchestrator.py`) is called by
`ChatService.stream_chat()` (`application/services/chat.py`) and
exercised end-to-end — real FastAPI routing, real Postgres, the real
LangGraph checkpointer, real guardrails — by
`tests/e2e/test_chat_stream.py`. See that test's module docstring for
the full "what's real vs. what's mocked" accounting. The streamed text
is the guardrail-reviewed answer itself, sent in slices once review is
done — the same text `ChatService` persists; there is no second
generation. Every stream opens with a `progress` event and sends one per phase, with an SSE `: keep-alive` comment after each quiet `CHAT_STREAM_KEEPALIVE_S` (the route's `with_keepalive()`, `api/utilities/streaming.py`; `tests/e2e/test_chat_stream_heartbeat.py`). With the runtime setting `chat.provisional_stream` (default off) the stream also carries `working` messages and the agent's draft answer, PII-redacted, before the answer gate and the harmful-content judge, then a `correction` event if those checks change it (`orchestration/provisional.py`, `core/stream_events.py`). What is persisted is always the reviewed
answer. Provisional cases: `tests/e2e/test_chat_stream_provisional.py`.

---

Known architecture and security gaps are tracked privately by the maintainers.
