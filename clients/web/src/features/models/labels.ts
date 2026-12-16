import { ApiError } from "@/lib/api/errors";

import type {
  CheckError,
  FallbackReason,
  ProviderModel,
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
};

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
  LLM_MODEL_NOT_SELECTABLE: "Only a ready model can be picked.",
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
]);
