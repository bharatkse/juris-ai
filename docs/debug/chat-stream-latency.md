# Chat stream latency: `what is article 21 in india?`

Target: `POST /api/v1/chat/stream` completes within 60 s (95% of runs) with a
real answer or a clear typed partial, never an empty body or a generic error.
Measured 2026-12-06/07 on the dev stack.

## 1. Setup and method

- **Route**: `POST /api/v1/chat/stream`, multipart form `conversation_id` +
  `message` (+ optional `files`), JWT auth. `ChatService.stream_chat()` →
  `AIOrchestrator.stream()`; the route encodes each chunk as SSE
  (`event: message` per slice, `event: complete` last, `event: error` on a
  failure after the stream started). Headers: `Cache-Control: no-cache`,
  `X-Accel-Buffering: no`; no gzip middleware.
- **Host**: Intel i5-1135G7 laptop (4 cores / 8 threads, CPU-only), 31 GB RAM
  with ~6 GB of swap in use. Ollama `qwen3:8b` on CPU (10 GB loaded,
  `num_ctx` 32768). Groq `openai/gpt-oss-120b` (answers) and `gpt-oss-20b`
  (guardrail judge), on-demand tier (8,000 tokens/minute).
- **Config**: `services/juris-api/.env` sets `PLANNER_TIMEOUT_S=45` (code
  default 8). No `system_settings` rows unless a scenario sets one.
- **Harness**: an SSE client that records time to first byte, first
  `message` event, gaps, total, final text, error code, and the persisted
  `conversation_events` rows, joined to the server's per-turn
  `Turn timing` line and, after the fix below, to every log line of the
  turn by `trace_id`.
- **Scenarios**: A defaults; B `rag.enabled=false`; C
  `routing.provider=local`; D both. Each with a fresh conversation, plus A
  and C with two earlier turns ("history"). Cold = first request after
  `docker compose up --force-recreate api`.

## 2. Ranked bottlenecks (evidence)

| # | Bottleneck | Evidence | Effect |
|---|---|---|---|
| 1 | **Model weights loaded inside the first request after a recreate** (reranker and embedder downloaded from Hugging Face at ~2 MB/s; no persistent cache; "preload" built the objects, not the weights) | Cold A: `Loading reranker model` at the first search, `model.safetensors` download, `Reranking cancelled` 250 s later at the 300 s deadline | 300.4 s, empty body, generic `EXECUTION_ERROR` |
| 2 | **Local planner on CPU** | `qwen3:8b`: 929 prompt / ~90 output tokens, 22-28 s; Ollama's own breakdown: prompt eval 0.3 s (prefix cache hit) or ~19 s (miss), generation ~22 s at ~3.5 tok/s. With history: 45-50 s | 90% of every warm turn; with history the planner reached its 45 s limit |
| 3 | **Groq transient failures not retried** | 4 `httpcore.ConnectTimeout` (the SDK's 5 s connect limit; a normal connect from the container is ~25 ms, TLS ~60 ms) and 2 `400 json_validate_failed` in ~50 calls, all raised as non-retryable | Turn ended "the model provider took too long / is unavailable", or `PLANNING_TIMEOUT` when it hit the planner failover |
| 4 | **No turn-level budget** | Request deadline hard-wired to the 300 s graph timeout; planning could use up to 45 s, then the failover took what was left | History turns ended with no time to answer |
| 5 | **Token encoding downloaded in a request** | First token-quota check after a recreate: `tiktoken.get_encoding("cl100k_base")` fetched over the network, synchronously on the event loop; a DNS failure surfaced as `INTERNAL_SERVER_ERROR` | One cold turn failed in 4 s |
| 6 | **Embedding model loaded inside the answer check** | Answer evaluator's similarity call (10 s timeout) loaded the cold embedder; the general-knowledge gate fails closed when relevance can't be scored | A good answer (1.45 s from Groq) replaced by the no-evidence reply |
| 7 | **Dev reloader polling** | `uvicorn --reload` with `WATCHFILES_FORCE_POLLING` (300 ms): PID 1 used 71% of a core at idle | CPU taken from Ollama and the reranker |
| 8 | **Purge path could freeze every chat turn** | The compliance-log purge's `ALTER TABLE compliance_log DISABLE TRIGGER` (here from an e2e test against the shared dev database) queued an ACCESS EXCLUSIVE lock behind a live turn's open transaction; the same turn's separate compliance insert queued behind the ALTER, so the turn never committed. `pg_stat_activity`: idle in transaction 44 min | One chat turn held 45 min (`Turn timing: total=2722622ms`); the turn deadline doesn't govern a database lock wait |
| 9 | **Groq tokens per minute** (external) | Per turn: ~2.9k tokens (local plan) or 6.6-8.2k (Groq plan, with history); 8k TPM cap; 429 `retry-after` 13-30 s | Back-to-back or concurrent turns wait or fail with the typed "usage limit" reply |

Ruled out, with evidence:

- **Event-loop blocking during a turn**: `/health` polled every 100 ms while
  a turn ran: p50 7 ms, nothing over ~130 ms outside the startup warm-up
  (model init in a worker thread holds the GIL: stalls of 0.6-2.2 s, once
  per process start). The Hugging Face download did not block the loop
  either (health checks kept arriving every 30 s).
- **Warm-up vs real-call mismatch (Ollama)**: the warm-up sends the same
  `num_ctx`; the warm-up's `/api/generate` takes ~7 ms (no reload), and the
  first real call reports `load_ms` ≈ 0.
- **Database**: retrieval (vector + keyword + fusion) takes 50-90 ms in a
  turn; the vector query is 0.4 ms (`EXPLAIN ANALYZE`, 170 chunks: a
  sequential scan is the right plan at this size).
- **Rerank compute**: already batched (8 pairs), in a worker thread, with a
  deadline check between batches and a candidate cap; ~1 s warm.
- **History pollution**: failed turns are stored with `answered=false` and
  left out of later prompts (`ChatService`).
- **Streaming buffering**: no proxy or gzip in the path; `X-Accel-Buffering:
  no` is set. All events arrive within ~30 ms of each other because the
  stream sends the guardrail-reviewed answer in slices (by design, see §5).
- **Lifecycle**: every run ended in a terminal state (`completed`,
  `no_evidence`, `failed_llm`) and was persisted; none left `RUNNING`.

## 3. Fixes

| Fix | Where |
|---|---|
| `turn.deadline_s` (default 60) and `turn.answer_reserve_s` (default 15) runtime settings; the turn deadline is `min(graph timeout, turn.deadline_s)`, opened before summarization and planning | `config/agent_policy.py`, `config/runtime_settings.py`, `core/runtime_config.py`, `AIOrchestrator._request_deadline()` |
| Planning fits in the turn less the answer reserve: the local call stops at `remaining - reserve - min_fallback`, the failover gets `max(remaining - reserve, min_fallback)` | `agentic/planning/llm_planner.py` |
| Retrieval stops reranking, or waiting for a model still loading, when only the reserve is left (fused order instead) | `wiring/factories/rag.py` `_rerank_seconds_left()`, `juris_rag/reranker.py` `_loaded_model()` |
| Groq: retry a connect timeout (nothing was sent) and `json_validate_failed`, within the deadline; a read timeout is still not retried | `adapters/clients/llm/groq.py` `_retryable()` |
| Typed `504 EXECUTION_TIMEOUT` (client-facing message) when the graph runs out of time, instead of a generic `EXECUTION_ERROR` | `core/exceptions/execution.py`, `agentic/execution/session.py` |
| Embedding and reranker weights loaded in the background at startup | `juris_rag` `warm_up()`, `RagRuntime.warm_up()`, `main.py` |
| Models load from the local cache first (`local_files_only`), the Hub only on a miss; a failed startup warm-up is retried (`RAG_WARM_UP_ATTEMPTS`=3, `RAG_WARM_UP_RETRY_S`=20). After a host resume the container started before DNS worked and the warm-up failed; warm-up is now ~8 s with no network | `juris_rag/_model_cache.py`, `wiring/rag_runtime.py` |
| Groq `output_parse_failed` retried like `json_validate_failed` | `adapters/clients/llm/groq.py` |
| Planner history trimmed (`PLANNER_HISTORY_*`) and the circuit breaker kept per routing mode | `agentic/planning/` (`docs/debug/local-planner-speed.md`) |
| Hugging Face cache on a named volume (`model_cache`) | `docker/server/docker-compose.yml`, `setup.sh` (removed on uninstall) |
| tiktoken encoding shipped in the image; loaded at startup in a worker thread | `docker/server/Dockerfile`, `warm_up_token_counter()` |
| The purge's `DISABLE TRIGGER` gives up after a transaction-local `lock_timeout` (5 s) instead of queueing behind live turns | `adapters/persistence/sqlalchemy/repositories/compliance_log.py` |
| Reloader polls every 1 s (71% → 37% of a core at idle) | `docker/server/docker-compose.yml` |
| Every JSON log line carries the turn's `trace_id`; Ollama's load / prompt-eval / generation times are logged per call | `adapters/observability/logger.py`, `adapters/clients/llm/local.py` |

## 4. Results (seconds; total = stream closed, first text = first `message` event)

Final state, 2026-12-08 (A warm/history, C history) and 2026-12-07 (cold
B/C/D after a container recreate). "Before" is the first measurement.

| Scenario | Before: total p50 / max | Before: outcomes | Now: total p50 / max | Now: outcomes |
|---|---|---|---|---|
| A cold (recreate) | 300.4 (n=1) | empty, `EXECUTION_ERROR` | 30.5 / 30.7 (n=3) | 3 answers |
| A warm | 28.4 / 38.5 | 4 answers, 1 no-evidence | 25.9 / 28.2 | 5 answers |
| A history | 48.4 / 50.2 (n=4) | 2 answers, `PLANNING_TIMEOUT`, "provider unavailable" | 40.9 / 44.3 (n=9) | 6 answers, 2 "usage limit" (Groq 429), 1 "provider unavailable" (Groq `output_parse_failed`, now retried) |
| B cold (recreate) | not run | | 29.4 / 45.8 | 5 answers |
| B warm | 28.9 / 38.2 | 5 answers | 8.9 / 38.3 | 5 answers |
| C cold (recreate) | not run | | 33.1 / 49.4 | 5 answers |
| C warm | 28.0 / 44.8 | 5 answers | 26.4 / 39.2 | 5 answers |
| C history (local only) | 45.1 / 48.5 (n=4, after the first fixes) | 2 answers, 2 `PLANNING_LOCAL_MODEL_UNAVAILABLE` | 40.0 / 42.6 (n=4) | 3 answers, 1 "usage limit" (Groq 429) |
| D cold (recreate) | not run | | 28.8 / 36.2 | 5 answers |
| D warm | 28.1 / 28.9 | 5 answers | 27.7 / 36.8 | 5 answers |
| A, 5 concurrent | not run | | 21.8 / 46.0 | 2 answers, 1 "usage limit", 2 `PLANNING_UNAVAILABLE` (Groq 429) |

Every run finished under 60 s. The non-answers are typed messages caused by
Groq: its 8k tokens/minute limit under back-to-back benchmark turns, and
one `output_parse_failed` (retried since). History plans are now 31-41 s
(local) instead of 45-50 s, from the planner's history trimming.

Phase breakdown, A warm (now): plan 23.0 s p50 (89%), execute 2.1 s (8%),
guardrails 0.1-0.6 s, authorize 3 ms, validate/aggregate ~0.

**Profile (`py-spy`, one warm A turn, 27.6 s):** 55 on-CPU samples at 50 Hz,
about 1.1 s of CPU in the API process for the whole turn: half reranker and
embedder inference in worker threads, half the asyncio loop. The rest is
waiting on Ollama (~24 s) and Groq (~2-3 s).

**Event loop:** `/health` polled every 100 ms during a turn: p50 7 ms,
nothing over ~130 ms outside the startup warm-up (model initialisation in
a worker thread holds the GIL: stalls of 0.6-2.2 s, once per process start).

First text equals the total in every scenario: the stream sends slices of
the guardrail-reviewed answer, so nothing is sent before the turn ends.
When planning runs on Groq (B, and A while the planner's circuit is open),
the whole turn takes 4.1-5.3 s, so first text arrives under 10 s.

Not in the table: runs during the first-ever model download (before the
tiktoken and reranker-reserve fixes; one 500, two at the deadline), and a
run that spanned a host suspend (the judge's Groq request was in flight).

## 5. What the 60 s target needs that code here can't give

- **Local-only planning with history on this CPU (C history)**: a plan with
  two earlier turns takes 42-50 s, generation-bound at ~3.5 tokens/s; with
  a 60 s turn and 15 s reserve the planner has 45 s, so about half these
  turns end with the typed 503. Needs a GPU host, a smaller planning model,
  or a longer `turn.deadline_s` (and `planner.timeout_s`).
- **TTFT ≤ 10 s with the local planner**: the plan alone is 22-28 s on this
  host. Meeting it needs planning on Groq (`planner.timeout_s` at its code
  default of 8 s, or a GPU host). Streaming the answer before guardrails
  review would also need the guardrails to work on partial text; the
  current design streams only reviewed text.
- **Groq on-demand tokens per minute**: one Groq-planned history turn uses
  6.6-8.2k of the 8k/minute cap; five concurrent turns need ~15-25k. Needs
  a higher Groq tier, or smaller prompts.

## 6. Knobs

| Knob | Default | Effect |
|---|---|---|
| `turn.deadline_s` | 60 | End-to-end turn limit |
| `turn.answer_reserve_s` | 15 | Time planning and reranking leave for the answer |
| `planner.timeout_s` (`.env` sets 45) | 8 | Local plan limit; below the local plan time, plans go to Groq (~1.5 s, ~2-3k tokens) |
| `PLANNER_CIRCUIT_FAILURES` / `PLANNER_CIRCUIT_OPEN_S` | 2 / 300 | Skip the local planner after repeated failures (one breaker per routing mode) |
| `rag.rerank_max_candidates` | 8 | Rerank pairs per search |
| `WATCHFILES_POLL_DELAY_MS` (compose) | 1000 | Dev reloader CPU |

## 7. Not run

- A cold A run after the latest changes (the earlier 3 cold A runs are
  above; B, C and D were each run cold 5 times).
