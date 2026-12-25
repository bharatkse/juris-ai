"""
The LLM providers (LLM_PROVIDERS): fixed in config, the same for every user.

Each provider's models are fetched from its own model list
(llm_provider_models, LLMModelSyncService); a provider that needs a key uses
its one shared key (llm_provider_settings, else its env var). ``models_url``
is the provider's page of model ids, linked from Settings -> Models.

Timeouts are per provider, taken from the provider a turn's role resolves
to (after the user's own choice and any fallback):
- ``planner_timeout_s``: the planner's call (PLANNER_TIMEOUT_S / the
  planner.timeout_s runtime setting, when set explicitly, replaces local's
  only; wiring/factories/planner.py);
- ``agent_budget_s``: an agent's execution time budget (the answer role);
  never more than ``turn_deadline_s``;
- ``check_timeout_s``: a model check, a key test and a model-list fetch;
- ``turn_deadline_s``: one chat turn, end to end. A turn's deadline is the
  longest of the providers it uses: the routing and answer roles', and
  local's when the internal calls (judges, prompt classifier) run locally.
  turn.deadline_s, when set explicitly, overrides every provider; the
  graph's 300 s timeout caps either. A hosted provider's is at most
  HOSTED_TURN_DEADLINE_CAP_S (180 s): work that needs longer belongs in a
  background job, not a chat turn.

Hosted (Groq, xAI): every model either lists is a reasoning model
(config/model_catalog.py), sent reasoning_effort "low" unless a role sets
one. The agent's budget is at most the turn less the plan. Groq: 90 s per
turn, 30 s to plan, 50 s for the agent. xAI: 120 s, 30 s, 90 s, because it
writes slower (~60 tokens/s on grok-4.7) and a drafted document needs a
long answer. At xAI's default effort ("high") grok-4.7 planned in 19 s
and one agent decision ran past the 41 s left of a 60 s turn (trace
8ea8df88, 2026-12-16); at "low" it planned in 6.5 s. Each HTTP call has its own transport timeouts
(LLM_HTTP_*_TIMEOUT_S, config/llm.py), separate from these.
Anthropic (Claude): every listed model thinks adaptively (always on for
Sonnet/Opus 5.6 and Fable 5.2, on by default for Haiku 5.5) and is sent
output_config.effort "low" unless a role sets one. Started at Groq's
90 s / 30 s / 50 s; raise only on measured need (JA-126 replay). Its key
is server-side only (ANTHROPIC_API_KEY): key_entry False, so Settings ->
Models never stores one. catalog_only: Anthropic's model list includes
every older Claude model; only the catalog's are added and checked.
Local is slow without a GPU (qwen3:8b on CPU, measured 2026-12-15: planner
28-56 s, an agent decision 66-117 s, a whole turn 99-176 s), so its
defaults are far longer.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

# The longest turn a hosted provider may be given. A flow that needs more
# than this runs as a background job with status polling, not a chat turn.
HOSTED_TURN_DEADLINE_CAP_S = 180.0


class LLMProviderInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    base_url: str
    needs_key: bool
    models_url: str
    planner_timeout_s: float = Field(default=30.0, gt=0)
    agent_budget_s: float = Field(default=50.0, gt=0)
    check_timeout_s: float = Field(default=10.0, gt=0)
    turn_deadline_s: float = Field(default=90.0, ge=10, le=300)
    # Whether an admin may store the provider's key from Settings -> Models.
    # False: the env var (or the deployment's secrets) only.
    key_entry: bool = True
    # Only the models LLM_MODEL_CATALOG lists for this provider are taken
    # from its model list (the rest are never added, so never checked).
    catalog_only: bool = False

    @model_validator(mode="after")
    def _budgets_fit_the_turn(self) -> LLMProviderInfo:
        # An agent budget longer than the turn never applies: the turn's
        # deadline always cuts in first (the 120 s hosted budget under a
        # 60 s turn before 2026-12-16).
        if self.agent_budget_s > self.turn_deadline_s:
            raise ValueError(
                f"{self.label}: agent_budget_s ({self.agent_budget_s:g}) must not exceed "
                f"turn_deadline_s ({self.turn_deadline_s:g})"
            )
        if self.needs_key and self.turn_deadline_s > HOSTED_TURN_DEADLINE_CAP_S:
            raise ValueError(
                f"{self.label}: turn_deadline_s ({self.turn_deadline_s:g}) must not exceed "
                f"{HOSTED_TURN_DEADLINE_CAP_S:g} for a hosted provider"
            )
        return self


def default_llm_providers() -> dict[str, LLMProviderInfo]:
    return {
        "local": LLMProviderInfo(
            label="Local",
            base_url="http://localhost:11434",
            needs_key=False,
            models_url="https://ollama.com/library",
            planner_timeout_s=120.0,
            agent_budget_s=300.0,
            check_timeout_s=60.0,
            turn_deadline_s=300.0,
        ),
        "groq": LLMProviderInfo(
            label="Groq",
            base_url="https://api.groq.com/openai/v1",
            needs_key=True,
            models_url="https://console.groq.com/docs/models",
        ),
        "xai": LLMProviderInfo(
            label="Grok (xAI)",
            base_url="https://api.x.ai/v1",
            needs_key=True,
            models_url="https://docs.x.ai/docs/models",
            # Longer than Groq's 90 s: grok-4.7 writes ~60 tokens/s; a
            # 3.2k-token drafted rent agreement took 54 s for one decision
            # (replay of trace 8ea8df88, 2026-12-16: plan 6.7 s, turn 61 s).
            # 90 s allows ~5k output tokens, less than xAI's 8192 output cap
            # (config/model_budget.py): past that the deadline ends a draft.
            planner_timeout_s=30.0,
            agent_budget_s=90.0,
            turn_deadline_s=120.0,
        ),
        "anthropic": LLMProviderInfo(
            label="Anthropic",
            base_url="https://api.anthropic.com",
            needs_key=True,
            models_url="https://platform.claude.com/docs/en/about-claude/models/overview",
            planner_timeout_s=30.0,
            agent_budget_s=50.0,
            turn_deadline_s=90.0,
            key_entry=False,
            catalog_only=True,
        ),
    }
