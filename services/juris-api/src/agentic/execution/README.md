# src/agentic/execution/ — Executing a Validated Plan

Verified against the code on 2026-09-28.

## Purpose

`execution/` runs an already-validated `ExecutionPlanDTO` to completion.
It owns **coordination**, not **reasoning**: it decides which step runs
when (derived from `depends_on`, not `execution_mode` — see below),
drives each step through LangGraph, and assembles the collected agent
responses into one `OrchestratorResponse`. It does not create plans
(`planning/`), decide agent-level `TOOL_CALL`/`FINAL`/`DELEGATE`
reasoning (`agents/`), or perform authorization/approval
(`application/`, `agentic/policy/`).

Read this after `planning/README.md` (the plan this package consumes)
and alongside `agents/runtime/README.md` (what actually runs inside each
graph node) — this file is the layer in between.

## Entry points

| Class | File | Called by |
|---|---|---|
| `Executor` | `executor.py` | `AIOrchestrator` (`orchestration/orchestrator.py`) — the only caller |
| `ExecutionSession` | `session.py` | `Executor`, once per call (request-scoped, not reused) |
| `ExecutionGraphFactory` | `graph/factory.py` | `ExecutionSession`, to build+compile the LangGraph graph for this plan |
| `ExecutionGraphBuilder` | `graph/builder.py` | `ExecutionGraphFactory` — stateless, translates `depends_on` into LangGraph edges |
| `AgentExecutionNode` | `graph/nodes.py` | LangGraph itself, once per graph node (= once per plan step) |
| `ResponseValidator` | `validation/response.py` | `AIOrchestrator` (injected in `wiring/composition.py:93`), after `Executor` returns |
| `ResponseAggregator` | `aggregation/response.py` | `AIOrchestrator` (injected in `wiring/composition.py:94`), after validation passes |
| `ExecutionSession._finish()` / `_prepare_action()` | `session.py` | every run and resume: forwards a pending action through `ActionWorkflowService` (RBAC + approval creation), sets `WAITING_FOR_APPROVAL`, assembles state/memory |
| `AgentResponseMapper` | `aggregation/mapper.py` | `AgentExecutionNode`, per FINAL/NEED_INPUT step, to build the per-step `AgentResponseDTO` |
| `ExecutionStateAssembler` | `state/assembler.py` | `ExecutionSession`, to build/read `ExecutionGraphState` |

`Executor` exposes two methods, both delegating to a fresh
`ExecutionSession`:

- `execute()` — runs the plan; returns one `ExecutionResultSchema`.
  Used by both `AIOrchestrator.handle()` and `stream()` (streaming
  slices the reviewed answer in the orchestrator; with
  `chat.provisional_stream`, the agent runtime publishes its draft and
  progress through `core/stream_events.py`, and the orchestrator forwards
  them while `execute()` runs). Files attached to the chat message are parsed here, once,
  into the graph's initial `reasoning_context` (`attachments.py`), so
  every step starts from them and the checkpoint keeps them for
  `resume()`. A file that can't be used (unsupported, unreadable, or
  withheld for a prompt-injection pattern) becomes a note, not evidence.
- `resume()` — resumes a LangGraph run paused mid-graph by a gated
  tool call (`email_send`/`slack_post`, via `interrupt()`). One exception to
  "Executor doesn't decide business rules": actually invoking the
  now-approved tool happens *here*, once, before the graph resumes —
  not inside the replayed node, because LangGraph replays a resumed
  node's whole function body from the top, and a tool call must not
  run twice. See `AgentContinuationService._execute_gated_tool()`'s
  docstring (`agents/runtime/continuation.py`) for the full hazard and
  `saved_step()`'s (`replay.py`) checkpointing fix for ordinary (ungated)
  tool calls, the agent's decisions and the quality verdicts in the same turn.

Every run and resume goes through `RunTracker.track()` (`runs.py`; implemented
by `application/services/agent_runs.py`): it commits an `agent_runs` row naming
the conversation before the graph writes any checkpoint, refuses a deleted
conversation, and stops the run with `ConversationDeletedError` when the
conversation is deleted meanwhile.

## Request flow

```mermaid
flowchart TD
    ORCH[AIOrchestrator] --> EXEC["Executor.execute() /<br/>resume()"]
    EXEC --> SESSION["ExecutionSession<br/>(session.py, request-scoped)"]
    SESSION --> ASSEMBLE["ExecutionStateAssembler<br/>builds initial ExecutionGraphState"]
    SESSION --> FACTORY["ExecutionGraphFactory.create()<br/>(graph/factory.py)<br/>run under wait_for + deadline_within(what is left<br/>of the turn's deadline, at most 300 s);<br/>out of time: EXECUTION_TIMEOUT (504)"]
    FACTORY --> BUILDER["ExecutionGraphBuilder.build()+compile()<br/>(graph/builder.py)<br/>topology = plan.steps[*].depends_on"]
    BUILDER --> GRAPH["Compiled LangGraph<br/>(Postgres checkpointer attached)"]
    GRAPH -->|per step, once dependencies COMPLETED| NODE["AgentExecutionNode.__call__()<br/>(graph/nodes.py)"]
    NODE --> AEXEC["AgentExecution.start()<br/>-> AgentContinuationService.seed_evidence()<br/>-> handle.reason()<br/>(agents/runtime/execution.py)"]
    AEXEC --> CONT["AgentContinuationService.execute()<br/>(agents/runtime/continuation.py)<br/>handles TOOL_CALL loop + _gate_final"]
    CONT --> NODE
    NODE -->|FINAL / NEED_INPUT| MAPPER["AgentResponseMapper.map()<br/>(aggregation/mapper.py)<br/>builds AgentResponseDTO incl. citations/sources"]
    MAPPER --> STATE["ExecutionGraphState<br/>memory_updates / execution_state_updates"]
    GRAPH -->|all steps resolved, or interrupt() for a gated tool| FINISH["ExecutionSession._finish()"]
    FINISH --> PREP["_prepare_action()<br/>ActionWorkflowService: RBAC authorize_action,<br/>create Approval, status WAITING_FOR_APPROVAL"]
    PREP --> RESULT["ExecutionResultSchema<br/>(state, artifacts, action, approval)"]
    RESULT --> EXEC
    EXEC --> ORCH
    ORCH --> VALIDATOR["ResponseValidator.validate()<br/>(validation/response.py, called by AIOrchestrator)<br/>non-empty, unique-per-agent, non-empty content"]
    VALIDATOR --> AGG["ResponseAggregator.aggregate()<br/>(aggregation/response.py, called by AIOrchestrator)<br/>merges content/citations/sources/metadata"]
```

## Concurrency: derived from `depends_on`, not `execution_mode`

`ExecutionPlanDTO.mode` (`SEQUENTIAL`/`PARALLEL`/`HYBRID`) is recorded
for telemetry only — nothing in this package branches on it.
`ExecutionGraphBuilder._add_edges()` derives the actual LangGraph
topology purely from each step's `depends_on`:

- No `depends_on` → edge from `START` (runs concurrently with any
  other step that also has none).
- One dependency → edge from that step.
- Multiple dependencies → a LangGraph multi-edge; the step only
  becomes eligible once *all* listed dependencies have a `COMPLETED`
  status (`ExecutionGraphBuilder._dependencies_completed()` — `PARTIAL`,
  `FAILED`, and `SKIPPED` do not satisfy it, and an unsatisfied step is
  itself marked `SKIPPED`, not blocked forever).
- A step nothing depends on gets an edge to `END`.

Because two steps with no dependency relationship between them (in
either direction) are free to start at the same time, **the same
agent must never be assigned to two such steps** — `planning/validator.py`
(`ExecutionPlanValidator._validate_agent_concurrency`) now rejects that
shape before this package ever sees the plan. Before that fix existed,
this was exactly how `DuplicateAgentResponseError` reached
`ResponseValidator._validate_unique_agents` in production: both steps'
graph nodes ran concurrently, both agent calls succeeded individually,
and only the post-execution uniqueness check caught the conflict —
after two real LLM calls had already run. See `planning/validator.py`
for the fix; this package's own defenses (`ResponseValidator`) remain
as a second, independent backstop, not the primary guard.

## Runtime state ownership

Three runtime objects live for the duration of one `ExecutionSession`
(graph nodes must not construct or mutate these directly — they only
return the update dicts `graph/nodes.py` builds):

- **`ExecutionGraphState`** (`graph/state.py`) — the LangGraph state
  dict itself: `execution_state_updates` (append-only step status
  history — see `ExecutionGraphBuilder._latest_step_statuses()`,
  which resolves "latest" by walking this list in reverse rather than
  overwriting in place), `agent_decision_updates`, `memory_updates`,
  `reasoning_context`, `conversation`, `context`.
- **`ExecutionMemorySchema`** (`schemas/memory.py`) — step results, retrieved
  content, entities, and other intermediate artifacts a later step's
  agent may read via `reasoning_context`.
- **`ExecutionStateAssembler`** (`state/assembler.py`) — builds the
  initial `ExecutionGraphState` for a fresh run (`assemble_state`) and
  reads back `ExecutionMemorySchema`/action state after the graph finishes
  (`assemble_memory`, `assemble_action`).

## Validation and aggregation

Both classes live in this package but are **called by `AIOrchestrator`**,
not by `ExecutionSession`. `ResponseValidator` (`validation/response.py`) runs once,
after `Executor` returns, on the flat list of `AgentResponse`s the
orchestrator extracted from the result's artifacts:

1. `EmptyResponseError` if the list is empty.
2. `DuplicateAgentResponseError` if the same `agent_name` appears twice
   — see the concurrency section above for why this can only still
   happen if `planning/validator.py`'s own guard is somehow bypassed;
   treat a hit here as a real bug, not routine.
3. `EmptyContentError` if any response's `content` is blank.

`ResponseAggregator` (`aggregation/response.py`) then merges the
validated responses' content, citations, sources, and metadata into
one `OrchestratorResponse` — it does not re-derive or paraphrase
anything; citations/sources are carried through verbatim from what
`AgentResponseMapper` already built per step. By design,
`RetrievedContentDTO` must survive unmodified from the tool call
through the agent's prompt builder into `AgentResponseDTO`, and from
there into this aggregator's `sources`/`citations` output — never let
an agent regenerate or paraphrase source metadata from the LLM output.

---

Known architecture and security gaps are tracked privately by the maintainers.
