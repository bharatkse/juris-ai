# Groq tokens per chat turn, and options for the on-demand limits (2026-12-08)

Measurement only: nothing here changes behaviour. The options at the end
need a decision first.

## Limits on the current tier

`openai/gpt-oss-120b`, on-demand tier: 8,000 tokens per minute (TPM) and
200,000 tokens per day (TPD), rolling. On 2026-12-08 the daily limit ran
out during the provisional-stream benchmark ("Used 198721, Requested 2223
... try again in 6m47s"); every agent call then failed, and turns ended
with the generic "couldn't finish" fallback, with no message saying that
it was a quota, or when it frees up.

## Tokens per turn (measured)

From the API's `llm_call_tokens` log lines (`adapters/clients/llm/base.py`),
grouped by trace, 2026-12-07 16:30 to 2026-12-08 11:20 UTC: 57 turns that
reached the answer call, default routing (planner on local qwen3:8b), RAG
on, fresh conversations unless noted.

| Per turn | Median | p90 | Max |
|---|---|---|---|
| Groq, answer call (`max_tokens=2048`) | 3,073 | 3,926 | 4,510 |
| Groq, other calls (coverage, groundedness, harmful-content judges; planner failover) | 524 | 2,710 | 3,747 |
| **Groq total** | **3,650** | **6,779** | **8,257** |
| Local planner (qwen3:8b, not Groq) | 1,018 | 1,170 | 1,176 |

The answer call's completion is about 490 tokens (median); the rest is
prompt: system instructions, tool catalog, evidence, history.

Other Groq calls per turn: none in 11 turns, one in 32, two in 8, three in
6. The 0-call turns are library misses (no groundedness judge); the 3-call
turns include a planner failover to Groq.

At the median a turn uses 46% of a minute's allowance, so two turns in the
same minute can hit TPM; at p90 one turn nearly fills it. The day's
allowance is about 55 median turns.

## What history adds (measured)

Same question with two earlier turns whose answers are real dev answers
(2,015 and 2,212 characters), prompts built with the app's own builders,
counted with its tokenizer (script: `prompt_tokens.py` in the session
scratchpad; no LLM calls):

| Prompt | No history | 2 earlier turns | Added |
|---|---|---|---|
| Planner (current trimming: 4 messages, 300 chars per answer) | 645 | 795 | +150 |
| Planner, untrimmed (before 2026-12-07) | 645 | 1,554 | +909 |
| Agent answer call (system + history + question; evidence and tools excluded, identical both ways) | 1,417 | 2,326 | **+909** |

So each earlier turn adds about 450 tokens to the Groq answer call (the
agent keeps full history until `fit_to_budget` trims it at the 8,000-token
per-request cap); the planner is local by default and already trimmed.
With history, the median turn goes from about 3,650 to about 4,560 Groq
tokens after two turns, and to the per-request cap after about eight.

## Options (not applied)

1. **Trim the agent's history like the planner's** (keep the last N
   messages, cut long earlier answers to their first few hundred
   characters; the rolling summary already covers older turns). Largest
   saving for follow-ups: about 450 tokens per earlier turn. Risk: answers
   that depend on the exact wording of an earlier answer; needs the
   follow-up cases of the routing/answer golden sets.
2. **A more compact answer prompt.** The system prompt plus tool catalog
   is about 1,400 tokens of every answer call. Shortening the
   instructions and listing tool parameters only for tools the step can
   use could save a few hundred tokens per call. Risk: the answer-quality
   calibration (`agentic/evaluation`) was tuned on the current prompt;
   rerun it and the RAG eval.
   A compact *planner* prompt saves Groq tokens only on failover (local
   planner by default).
3. **Per-minute and per-day budgeting with a typed message.** Read Groq's
   `x-ratelimit-remaining-tokens` / `x-ratelimit-reset-tokens` headers
   after each call; before the next one, if its estimated tokens exceed
   what's left, wait for the reset when that fits the turn deadline, else
   end the turn with a typed error (e.g. 429 `LLM_RATE_LIMITED` with
   `Retry-After`, distinguishing per-minute from daily) instead of the
   generic fallback. No change to answers; the user sees why and when.
4. **Plan caching.** Cache the plan for a normalized question plus the
   history's topic and the agent-capability version, for a short TTL. Saves
   the ~23 s local planning on repeated questions more than Groq tokens
   (the planner reaches Groq only on failover). Risk: a cached plan for a
   follow-up whose meaning depends on history; key on the trimmed history.
5. **Skip the coverage judge when the reranker is confident** (score above
   a calibrated threshold). Saves one ~400-token call on covered questions.
   Needs calibration on the golden set.
6. **A higher tier** removes the daily ceiling; the per-turn numbers above
   are the input for sizing it.
