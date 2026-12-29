# Local planner speed (CPU host, 2026-12-07)

Question: can local-only planning (`routing.provider=local`, no failover)
with conversation history fit a 60 s turn on the reference laptop CPU
(i5-1135G7, 4 cores, no GPU)? Planning has `turn.deadline_s` (60) less
`turn.answer_reserve_s` (15) = 45 s.

## Method

The real `LLMPlanGenerator` (real planning prompt, capability block from
`agent_policies`, real structured-output schema and validator) against
Ollama on the host, recording Ollama's own timings per call. 20 standalone
routing cases (`scripts/python/bench_planner.py`'s questions) and 4 follow-ups
whose routing depends on the previous turn ("Draft that clause...", "Was
it struck down?"). Labels: expected agent set per case, written for this
benchmark; an empty plan is invalid (`ExecutionPlanValidator`) and the
legal agent is the general-purpose one, so requests no tool serves expect
`legal`. History runs use two earlier turns, made unique per case so the
history isn't served from Ollama's prompt cache across cases (the system
prompt is, as in production). The first, cold call of each run is
excluded from the timings.

## How time depends on prompt and output

| | qwen3:8b | qwen3:4b |
|---|---|---|
| Prompt eval, uncached | ~11 tokens/s | ~21 tokens/s |
| Prompt eval, system prompt cached (930 tokens) | 3.7 s | 1.8 s |
| Generation | 3.4-3.7 tokens/s | 4.5-6.1 tokens/s |
| Plan output | 85-100 tokens (one step), 150-170 (two steps) | same |

A plan is mostly fixed JSON (intent, mode, step id, agent, depends_on,
stage, arguments, metadata); the step instruction is 15-25 tokens.
Generation is 80-90% of a plan without history. Each uncached history
token costs ~0.09 s (8b) / ~0.05 s (4b); each output token ~0.27 s / ~0.18 s.

## Results

| Model | Cases | History | Correct | Plan s p50 / max | Prompt tokens | Prompt eval s | Output tokens | Generation s |
|---|---|---|---|---|---|---|---|---|
| qwen3:8b | standalone (20) | none | 18/20 | 27.4 / 31 | 933 | 3.7 | 89 | 24.0 |
| qwen3:8b | follow-up (4) | full | 3/4 | 51.7 / 60.0 | 1158 | 24.8 | 99 | 28.5 |
| qwen3:8b | follow-up (4) | trimmed | 3/4 | 43.6 / 46.7 | 1044 | 14.5 | 98 | 28.9 |
| qwen3:4b | standalone (20) | none | 20/20 | 16.6 / 29.6 | 927 | 1.8 | 88 | 14.7 |
| qwen3:4b | follow-up (4) | full | 4/4 | 39.0 / 45.6 | 1152 | 16.9 | 94 | 22.0 |
| qwen3:4b | follow-up (4) | trimmed | 4/4 | 27.5 / 33.8 | 1038 | 7.9 | 96 | 19.6 |
| qwen3:4b | follow-up (4) | trimmed + compact schema + 160-token cap | 4/4 | 30.4 / 34.3 | 1040 | 8.4 | 97 | 21.9 |
| qwen3:4b | standalone (10) | none + compact + cap | 10/10 | 16.9 / 32.8 | 928 | 2.2 | 85 | 15.5 |
| Groq (gpt-oss-120b) | follow-up (4) | full / trimmed | 4/4 / 4/4 | 1.4 / 3.0 | | | | |

qwen3:8b's misses: a clause review and a clause comparison routed to
`legal` instead of `contract`, and "Draft that confidentiality clause"
(follow-up) routed to `legal`. qwen3:4b routed all of them to `contract`.

"Trimmed" history: the last 4 messages, each assistant message cut to 300
characters. The 160-token cap only bounds outliers (it would truncate a
two-step plan of ~170 tokens); the compact schema (no `arguments`,
`metadata`) didn't shorten the output.

## Changes applied

- **Planner history trimming** (`PLANNER_HISTORY_MAX_MESSAGES`=4,
  `PLANNER_HISTORY_ASSISTANT_CHARS`=300, `PlanningPromptBuilder`): same
  routing accuracy for qwen3:8b, qwen3:4b and Groq; 8-12 s off a local plan
  with history; fewer Groq tokens when Groq plans. Agents still get the
  whole history.

Not applied: the compact schema and the output cap (no measurable gain);
qwen3:4b (that would change the default model).

## Which combination fits 45 s of planning

| Combination | Plan with history (p50 / max) | Fits? |
|---|---|---|
| qwen3:8b, full history (before) | 51.7 / 60.0 s | no |
| qwen3:8b, trimmed history (now) | 43.6 / 46.7 s | at the edge: about half the turns exceed 45 s |
| qwen3:4b, trimmed history | 27.5 / 33.8 s | yes, with ~11 s to spare |

So local-only with history fits the 60 s turn on this CPU only with the
smaller model: `llm.local.model=qwen3:4b` (runtime setting; the model is
pulled). It routed at least as well as qwen3:8b on these 24 cases, but 24
cases is a small sample.

## `PLANNER_TIMEOUT_S`: 8 s (code default) vs 45 s (your `.env`)

Default routing (local first, Groq failover), on this host:

| | 8 s | 45 s |
|---|---|---|
| Who plans | Groq, after the first two local timeouts open the breaker (8 s lost on each of those turns, again every `PLANNER_CIRCUIT_OPEN_S`=300 s) | the local model (qwen3:8b ~27 s; with history ~44 s, often cut at 40 s and handed to Groq) |
| Turn total (warm) | 4.5-5.3 s | ~25 s without history; 45-54 s with history |
| Time to first text | the same as the total (see the streaming design) | |
| Groq tokens per turn | plan ~2.0-3.3k + answer ~2.9k + judge ~0.4k = 5.4-6.6k | answer ~2.9k + judge ~0.4k = 3.3k |
| Turns per minute within Groq's 8k tokens/minute | ~1.2-1.5 | ~2.4 |
| Ollama load | idle | one plan at a time; concurrent turns queue |

With qwen3:4b as the local model, 45 s would give ~17 s plans without
history and ~28 s with (trimmed), at the same 3.3k Groq tokens per turn.
