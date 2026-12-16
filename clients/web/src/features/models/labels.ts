import { ApiError } from "@/lib/api/errors";

import type {
  CheckError,
  FallbackReason,
  KeyTest,
  ModelStatus,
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
    title: "Planning",
    description: "Reads each question and decides how to answer it.",
  },
  query: {
    title: "Answers",
    description: "Researches and writes the answers.",
  },
};

export const LOCAL_HINT =
  "Local models run on your machine and can be slow without a GPU.";

export const STATUS_LABEL: Record<ModelStatus, string> = {
  needs_check: "Checking",
  ready: "Ready",
  failed: "Check failed",
  retired: "Retired",
};

const CHECK_MESSAGE: Record<CheckError, string> = {
  model_not_found: "The provider doesn't list this model any more.",
  structured_output_unsupported:
    "This model can't give the structured replies planning and answers need.",
  auth_failed: "The provider refused the key.",
  rate_limited: "The provider is limiting requests. Try again later.",
  timeout: "The provider didn't answer in time.",
  provider_error: "The provider returned an error.",
};

export function checkMessage(code: CheckError | null | undefined): string {
  return (code && CHECK_MESSAGE[code]) || "The check didn't pass.";
}

export function testResultMessage(result: KeyTest): string {
  return result.ok
    ? `The key works (${result.latency_ms} ms).`
    : checkMessage(result.error_code);
}

/** Why the first choice of a role can't be used now. */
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
