# Chat lifecycle failure: Article 21

## 1. Symptom

`POST /api/v1/chat` and `POST /api/v1/chat/stream` (router `services/juris-api/src/api/v1/endpoints/chat.py`, prefix `/chat`, mounted at `/api/v1`).

Input:

- `conversation_id`: `conv_e895b71ab23b42a5a6a8626c9d91e92d` (row exists; owner `user_acff569aa6ad441587a127951a7e2c9d`; title is the same question)
- `message`: `what is article 21 in india?`

The stream finishes **HTTP 200**. It is not a 500. The assistant row stored for request `9a805b9a-576e-4a14-940d-7ffc0739601f` (2026-12-04 05:58:38Z–06:01:41Z) is:

> I wasn't able to complete this request -- something went wrong while gathering the information needed to answer. Please try again.

The same string was stored the day before (`evnt_0d69833348ca436c9d831975dd7a5b05`).

Log excerpt (API container `juris_api`):

```
06:01:20.918 httpx  POST https://api.groq.com/openai/v1/chat/completions "HTTP/1.1 429 Too Many Requests"
06:01:20.919 groq._base_client  Retrying request to /openai/v1/chat/completions in 19.000000 seconds
06:01:41.386 httpx  POST ... "HTTP/1.1 200 OK"
06:01:41.389 adapters.clients.llm.groq  Generated completion using provider 'groq'. Finish reason: stop.
06:01:41.390 agentic.agents.runtime.lifecycle.guard  Execution time budget exceeded: elapsed_seconds=136.387 limit_seconds=120.0.
06:01:41.390 agentic.agents.runtime.lifecycle.lifecycle  Agent execution terminated partially: reason=partial_timeout.
06:01:41.402 agentic.orchestration.orchestrator  Execution ended without a FINAL response ... execution_status=partial
```

There is only one `check_time` warning. A second one would have been logged if continuation had called `begin_step` on a built action.

Prometheus on that process: `juris_ai_agent_decisions_total{decision_type="tool_call"}` 10, `{decision_type="final"}` 1, `juris_ai_agent_executions_total{termination="partial_timeout"}` 2.

## 2. Root cause

**Primary.** A tool decision that the model already returned is thrown away when the turn clock expires inside `begin_decision`, and nothing turns that partial stop into an answer.

`AgentExecutionHandle._execute_reasoning_attempt` (`services/juris-api/src/agentic/agents/runtime/execution.py`) checks the clock in `begin_step` / `begin_iteration` *before* `_reason()`, then calls `begin_decision()` *after* the provider returns. `begin_decision` (`lifecycle.py`) calls `check_time()` first. At elapsed 136.387s that denies with `TerminationReason.PARTIAL_TIMEOUT` and returns before `_handle_decision`, so the `TOOL_CALL` never gets an `AgentActionRequestDTO`.

`record_agent_decision` runs before `begin_decision`, which is why the tool-call counter moved and there is still no action.

`AgentContinuationService.execute` (`continuation.py`) then saw a `TOOL_CALL` with `action is None` and returned. `AgentExecutionNode._to_graph_update` (`execution/graph/nodes.py`) only writes an `AgentResponseDTO` for `FINAL` and `NEED_INPUT`. `AIOrchestrator._stream` (`orchestrator.py`, the "without a FINAL response" log) substitutes `_EXECUTION_FAILED_MESSAGE`.

The repro `services/juris-api/tests/repro/test_chat_article21.py` forces `started_at` 10000s in the past inside `_reason` and asserts the timeout sentence is what the graph update carries. Before the fix, `partial_response` was `""`.

**Why the clock was already over (secondary, same request).** The agent clock starts in `AgentExecution.start` (`execution.py`, `datetime.now(UTC)`), which is before `seed_evidence`. From session start `05:59:24.971` to the last Groq call `06:01:20.789` is ~116s of a 120s budget. In that window the log shows three sentence-transformers `Batches` runs of 35.7s, 34.6s and 29.1s (cross-encoder rerank, off the event loop via `asyncio.to_thread`), a SearXNG fetch that saved 0/5 pages, and four Groq decision calls. The last call started with about 4s left. `deadline_within(turn_remaining)` was set around `_reason`, but `GroqClient._generate` does not pass that clock into the SDK, so the 19s 429 sleep ran anyway and the 200 came back at 136s.

The indexed corpus cannot answer this question: `knowledge_sources` is only `it_act_2000.pdf` (143 chunks) and `reservation-1985.pdf` (27 chunks). `knowledge_chunks` contains 0 rows matching `article 21`. The planner still built one `legal_research` step. The agent kept calling tools until the clock, instead of stopping on a final answer.

## 3. Why it happens

1. `ChatService.stream_chat` writes the user event and calls `AIOrchestrator.stream`.
2. The planner tries Ollama (`qwen3:8b`), times out (`TimeoutError` at ~45s), and fails over to Groq. Plan: `legal_research`, one sequential step. This time is *outside* the agent clock.
3. `ExecutionSession.execute` starts the graph. `AgentExecutionNode` calls `AgentExecution.start` (status `RUNNING`, `started_at` now) then `seed_evidence` (retriever + rerank, ~36s) then `handle.reason()`.
4. Each `TOOL_CALL` goes back through `AgentContinuationService.execute`, which spends another rerank or a web fetch, then `reason()` again.
5. The last `reason()` is authorized (`begin_iteration` passes with ~4s left). Groq returns 429, sleeps 19s, then 200.
6. `begin_decision` → `BudgetGuard.check_time` (`guard.py`) sees `elapsed >= max_execution_time_seconds` and `AgentLifecycle._terminate_partial` sets `PARTIAL` / `partial_timeout`.
7. No action is built. No `AgentResponseDTO` is written. The orchestrator persists the generic failure string.

`begin_decision` checking the clock is intentional (`test_begin_decision_timeout_is_checked_before_decision_budget`). The bug is the missing handoff from that denial to a user-facing answer, plus the provider call not being cancelled at `remaining_seconds()`.

## 4. Ruled out

- Missing conversation: the row is present and not deleted.
- Illegal transition such as `start()` before `initialize()`: there is no `initialize`. New state is constructed as `RUNNING` in `AgentExecution.start`.
- Terminal state applied twice on this request: one `partial_timeout` line, then the session finished.
- `AnswerEvaluator` / `_gate_final` unwired: the timeout fired in `begin_decision`, before a `FINAL` reached the gate. Factories pass the evaluator into the continuation service.
- Singleton capturing a per-request session: `BudgetGuard` on `AgentExecution` only holds the frozen budget. `AgentState` is created per `start()`.
- `ContextVar` dropped on a task: the deadline ContextVar was set; the Groq client never read it. That is the secondary bug, not a lost context.
- `session_factory()` stored once: not on this path. The failure is before another DB write.
- SQLAlchemy `metadata` column: chat models use `message_metadata` (`event_metadata` before the RN-C1 rename) / `chunk_metadata`. No migration error in the log.
- Dataclass truthiness: not on the failing line.
- `AgentExecutionBudget` zeros: defaults are `max_iterations=10`, `max_execution_time_seconds=120`. The log shows the 120s limit, not a zero.
- Continuation infinite re-gate: the loop did not re-enter `_gate_final`. It stopped on a tool decision with no action.
- Empty tool registry: SearXNG was called and the retriever ran. Tools were bound.
- Missing Groq key: planner failover and the agent both got HTTP 200 from Groq. The 429 was rate limit, then a successful retry.
- Ollama down: the planner's first call timed out and Groq took over. The agent itself uses Groq.
- `check_intent()` / an LLM in authorization: the request passed auth and planning. No authorization denial in the log.
- Prompt-injection reject: no sanitizer block on the user message.
- `conversation_id` used as a retrieval predicate: `RetrieverTool` does not filter by conversation. The corpus is shared. The miss is that Article 21 was never ingested.

## 5. Other defects

1. **`AgentLifecycle.complete()` is never called** (`lifecycle.py`). A successful `FINAL` leaves `AgentState.status` at `RUNNING`. Callers treat the decision type as success. The `COMPLETED` status is dead.
2. **`rag_min_rerank_score` (default 0.3) is unused.** `config/llm.py` defines it; no retriever reads it. Off-corpus questions still return IT Act / Reservation Act chunks, so `require_evidence` does not take the no-evidence path and the agent keeps searching.
3. **Web fallback is not usable here.** SearXNG reported `google` access denied and `yahoo` HTTP error. A live query for Article 21 returned grammar and furniture pages. `content_fetch` logged `Fetched 0/5` for `dash.mydesi.net` policy URLs.
4. **Rerank cost.** Three ~30s CPU cross-encoder batches dominate the 120s turn. The models were already loaded (loaded 2026-12-03); this is predict time, not a cold start.
5. **The generic fallback mislabels a timeout as a tool failure** (`_EXECUTION_FAILED_MESSAGE` in `orchestrator.py`). Fixed for `partial_timeout` by mapping `TURN_TIMED_OUT_MESSAGE`. Other partial reasons with an empty `partial_response` still hit that string. `FAILED_LLM` is still unmapped: a provider error with no `partial_response` still becomes that generic string.
6. **Groq on-demand TPM is 8000; the prompt budget uses a 131072 window.** Replaying the same question on `conv_e895b71ab23b42a5a6a8626c9d91e92d` after several failed turns (2026-12-04 06:23:20Z–06:25:50Z) failed before the clock: `groq.APIStatusError` 413, `Requested 8882` against `Limit 8000` TPM, mapped to `ClientProviderError` → `TerminationReason.FAILED_LLM` → the generic string. `fit_to_budget` (`agents/prompts/token_budget.py`) never sees that account cap. This is not the original 06:01 failure (that call returned HTTP 200). A fresh conversation with no history does not hit it.

## 6. After the fix

`POST /api/v1/chat` with the same message, API reloaded on the patched tree:

| Conversation | HTTP | Assistant content |
|---|---|---|
| `conv_e895b71ab23b42a5a6a8626c9d91e92d` (history already over the TPM cap) | 200 | the generic failure string. Log: `Failed to generate completion` / 413, `execution_status=failed`, not `partial_timeout`. |
| `conv_b3417d2d2c71439bbb906f6a3aba5f53` (created for this check) | 200 | `I ran out of time while gathering sources for this question, so I can't give a grounded answer. Please try again.` |

The fresh conversation is the lifecycle fix. The original id now fails one step earlier, on the provider token cap in defect 6, so it never reaches `begin_decision`.

## Call chain

1. `POST /api/v1/chat` or `/api/v1/chat/stream` — `api/v1/endpoints/chat.py` (`chat`, `stream_chat`). Depends: `get_current_user`, `enforce_usage_limits`, `bind_library_acl`, `get_chat_service`. Request id is `request.state.context.request_id`.
2. `ChatService.chat` / `stream_chat` — `application/services/chat.py`. Creates the user event, opens the usage scope and the request deadline, calls the orchestrator, writes the assistant event, commits.
3. `AIOrchestrator.stream` / `handle` — `agentic/orchestration/orchestrator.py`. Authorize, plan, `Executor.execute`, validate, aggregate, guardrails.
4. Planner — `agentic/planning/llm_planner.py`, wired in `wiring/factories/planner.py`. Ollama first, one Groq failover.
5. `Executor` → `ExecutionSession.execute` — `agentic/execution/session.py`. Compiles the plan and invokes the graph under the graph deadline.
6. `AgentExecutionNode.__call__` — `execution/graph/nodes.py`. `AgentExecution.start` builds `AgentState` + `AgentLifecycle`. `seed_evidence`, `reason`, `AgentContinuationService.execute`.
7. `AgentExecutionHandle.reason` — `agents/runtime/execution.py`. `begin_step`, `begin_iteration`, `deadline_within`, `BaseAgent._reason` (Groq), `begin_decision`, `_handle_decision`.
8. Lifecycle — `agents/runtime/lifecycle/`. `BudgetGuard.check_time` / count checks, `LoopBreaker`, `AgentTerminator`. Statuses that exist: `RUNNING` (initial), `COMPLETED` (never applied), `PARTIAL`, `FAILED`. Waiting-for-approval is `ExecutionStatusEnum` on the graph, not this enum. There is no `CANCELLED`.
9. Continuation — `agents/runtime/continuation.py`. Tool calls through `tools/runtime/invocation.py` (`retriever`, web). `_gate_final` uses `AnswerEvaluator` when the decision is `FINAL`.
10. `LLMClient.generate` — `adapters/clients/llm/base.py` → `GroqClient._generate`. Usage meter and, after this fix, `asyncio.wait_for(remaining_seconds())`.
11. Node maps `AgentResponseDTO`. Orchestrator guardrails the text. `ChatService` persists it.

State is created in `AgentExecution.start` and mutated only by that handle's `AgentLifecycle`. The graph receives a copy of the result via `ExecutionStepUpdate` / `ExecutionArtifactUpdate`.


## 7. Round 2: making the turn answer (2026-12-04)

**Token cap.** The 413 was `Limit 8000, Requested 8882` (Groq on-demand TPM for `openai/gpt-oss-120b`). Reconstructed request, cl100k estimate with the code's +20% margin: system prompt 1613, `AgentDecision` response schema 782 (sent on every structured call, never budgeted before), tool catalog 312, step task 53, history 88 (5 short messages), seed evidence 1684 (5 chunks) = 4532 before any tool call. The other ~4300 were tool results added during the loop (one `web_research` result can reach ~6000). History was ~1%; excluding failed turns alone saves ~50 tokens and would not have fixed it. The 413 parser had a bug: Groq writes `Limit` before `Requested`, and the regex expected the reverse, so the numbers were lost.

**Fix.** `config/model_budget.py` (per model: context window, request cap 8000, output 2048; `LLM_MODEL_BUDGETS` overlay). `fit_to_budget` budgets min(window, cap) minus output, response schema and margin; keeps the latest user message; compresses evidence to id + excerpt before dropping it. `max_tokens` is always sent. A 413 refits once at limit/requested x 0.9 and retries; a second is `ClientRequestTooLargeError` with its own message. Groq SDK retries are off; `GroqClient._create` waits `retry-after` only when it fits the deadline.

**Off-corpus.** Retrieval scores cannot detect this miss. bge-small cosine: off-corpus top 0.60-0.71 vs the lowest answerable golden query 0.636. bge-reranker-base: "article 21" scores 0.996 against the Handlooms (Reservation of Articles) Act. An `EvidenceCoverageJudge` (one judge-model call, fail-open) decides after the seed retrieval; on a miss the passages are not evidence, the agent reasons with a note, and `_gate_final` gates its FINAL as labeled general knowledge (no citation marks, relevance >= 0.60).

**Reranker.** `CrossEncoder.predict` already applies `Sigmoid`; the reranker applied a second one, squeezing every score into [0.5, 0.73], so `rag_min_rerank_score` (unused) could never have filtered anything. Isolated predict (CPU, 4 threads): 20 full chunks 10.5 s, 8 x 400 chars 1.2 s. Golden set v2 (pass / MRR): production 20 full 90.00% / 0.671; 8 x 400 chars 90.00% / 0.647 (chosen, p50 1.8 s vs 12.6 s); floor 0.05 81.67% / 0.644; floor 0.3 70.00% / 0.567. So the floor is wired and defaults to 0.0.

**Real runs** (`POST /api/v1/chat`, real Groq/Ollama/Postgres; table in the session report): all three ended `completed`, `answer_basis=general_knowledge`, the label first, no citations; 81 s (planner waited out the 45 s Ollama timeout from `.env`), 30 s and 27 s.
