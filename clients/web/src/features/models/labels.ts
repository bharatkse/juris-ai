import { ApiError } from "@/lib/api/errors";

import type {
  CheckError,
  FallbackReason,
  PickableModel,
  ProviderModel,
  ReasoningEffort,
  RoleName,
} from "./api";

export const ROLES: readonly RoleName[] = ["routing", "query"];

/** The roles as GET /me/settings/llm names them. */
export const ROLE_FIELD = { routing: "planning", query: "answer" } as const;

export const ROLE_LABEL: Record<
  RoleName,
  { title: string; description: string }
> = {
  routing: {
    title: "Planning model",
    description: "Reads each question and decides how to answer it.",
  },
  query: {
    title: "Answer model",
    description: "Researches and writes the answers.",
  },
};

export const LOCAL_HINT = "Can be slow without a GPU.";

const CHECK_MESSAGE: Record<CheckError, string> = {
  model_not_found: "not listed by the provider any more",
  structured_output_unsupported: "no structured output",
  auth_failed: "the provider refused the key",
  rate_limited: "rate limited",
  timeout: "the provider didn't answer in time",
  provider_error: "the provider returned an error",
};

/** A failed check or fetch, as a short phrase ("rate limited"). */
export function checkMessage(code: CheckError | null | undefined): string {
  return (code && CHECK_MESSAGE[code]) || "the check didn't pass";
}

const RELATIVE = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const STEPS: readonly [Intl.RelativeTimeFormatUnit, number][] = [
  ["minute", 60],
  ["hour", 24],
  ["day", 30],
];

/** "just now", "5 minutes ago", "yesterday", … */
export function timeAgo(iso: string, now: Date = new Date()): string {
  const seconds = (now.getTime() - new Date(iso).getTime()) / 1000;
  if (seconds < 60) return "just now";
  let value = seconds / 60;
  for (const [unit, size] of STEPS) {
    if (value < size || unit === "day")
      return RELATIVE.format(-Math.floor(value), unit);
    value /= size;
  }
  return RELATIVE.format(-Math.floor(value), "day");
}

/** Newest first: dated before undated, newer first, then the id descending. */
export function newestFirst(a: ProviderModel, b: ProviderModel): number {
  const at = a.provider_created_at ? Date.parse(a.provider_created_at) : null;
  const bt = b.provider_created_at ? Date.parse(b.provider_created_at) : null;
  if (at !== bt) {
    if (at === null) return 1;
    if (bt === null) return -1;
    return bt - at;
  }
  return a.model < b.model ? 1 : a.model > b.model ? -1 : 0;
}

/** Why the first choice of a role can't be used now (after "Using X: "). */
export const FALLBACK_MESSAGE: Record<FallbackReason, string> = {
  no_key: "its provider has no API key",
  key_invalid: "its provider's key needs to be entered again",
  model_retired: "the provider no longer offers it",
  model_not_ready: "it isn't ready to use",
  no_ready_model: "its provider has no ready model yet",
  model_disabled: "your administrator hasn't enabled it",
};

export const EFFORT_LABEL: Record<ReasoningEffort, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra high",
  max: "Max",
};

/** The effort select's label for "no effort of my own": "Auto (low)". */
export function autoEffortLabel(model: PickableModel): string {
  const auto = model.default_reasoning_effort;
  return auto ? `Auto (${EFFORT_LABEL[auto].toLowerCase()})` : "Auto";
}

/** "1M context", "200K context"; null when unknown. */
export function contextLabel(tokens: number | null | undefined): string | null {
  if (!tokens) return null;
  if (tokens >= 1_000_000 && tokens % 1_000_000 === 0)
    return `${tokens / 1_000_000}M context`;
  return `${Math.round(tokens / 1000)}K context`;
}

function dollars(value: number): string {
  return `$${Number.isInteger(value) ? value : value.toFixed(2)}`;
}

/** "$2 / $10 per 1M tokens" (input / output); null when not given. */
export function priceLabel(model: PickableModel): string | null {
  const input = model.input_price_per_mtok;
  const output = model.output_price_per_mtok;
  if (input == null || output == null) return null;
  return `${dollars(input)} / ${dollars(output)} per 1M tokens`;
}

/** A model option: "claude-sonnet-5-6 · 1M context · $2 / $10 per 1M tokens". */
export function modelOptionLabel(model: PickableModel): string {
  const parts = [model.model];
  if (model.is_latest) parts.push("Latest");
  const context = contextLabel(model.context_window);
  if (context) parts.push(context);
  const price = priceLabel(model);
  if (price) parts.push(price);
  const label = parts.join(" · ");
  return model.selectable === false ? `${label} (not enabled)` : label;
}

const MESSAGES: Record<string, string> = {
  SETTINGS_RATE_LIMITED:
    "Too many requests in a short time. Wait a minute and try again.",
  SETTINGS_INVALID_VALUE: "That model can't be the default.",
  SETTINGS_KEY_LOCKED: "This setting is fixed by the server.",
  SETTINGS_VERSION_CONFLICT:
    "Someone else changed this. Reload the page and try again.",
  LLM_USER_SETTINGS_DISABLED: "Your administrator has turned this off.",
  LLM_CREDENTIAL_INVALID: "That doesn't look like an API key.",
  CREDENTIAL_TRANSPORT_KEY_INVALID:
    "The key couldn't be sent securely. Reload the page and try again.",
  LLM_PROVIDER_INVALID: "That provider isn't available.",
  LLM_MODEL_NOT_FOUND: "That model isn't offered any more. Reload the page.",
  LLM_MODEL_NOT_SELECTABLE: "That model can't be picked right now.",
  LLM_KEY_ENTRY_DISABLED: "This provider's key is set on the server.",
};

/** A plain sentence for a failed request; the server's text is never shown. */
export function errorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  return MESSAGES[error.code] ?? fallback;
}

/** "Groq · openai/gpt-oss-120b" */
export function modelName(
  labels: ReadonlyMap<string, string>,
  provider: string,
  model: string,
): string {
  return `${labels.get(provider) ?? provider} · ${model}`;
}

/** The providers' display names, kept in step with config/llm_providers.py. */
export const PROVIDER_LABELS: ReadonlyMap<string, string> = new Map([
  ["local", "Local"],
  ["groq", "Groq"],
  ["xai", "Grok (xAI)"],
  ["anthropic", "Anthropic"],
]);
