import { ApiError } from "@/lib/api/errors";

import type {
  ProviderTest,
  ReasoningEffort,
  RoleName,
  RoleProvider,
  Scope,
} from "./api";

export const ROLES: readonly RoleName[] = ["routing", "query"];
export const REASONING_EFFORTS: readonly ReasoningEffort[] = [
  "low",
  "medium",
  "high",
];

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

export const PROVIDER_LABEL: Record<RoleProvider, string> = {
  local: "Local model",
  groq: "Groq",
  xai: "xAI",
};

export const EFFORT_LABEL: Record<ReasoningEffort, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
};

const PROBE_MESSAGE: Record<NonNullable<ProviderTest["error_code"]>, string> = {
  LLM_CREDENTIAL_MISSING: "No key is set for this provider.",
  PROVIDER_AUTH_FAILED: "The provider refused the key.",
  PROVIDER_RATE_LIMITED:
    "The provider is limiting requests with this key. Try again later.",
  PROVIDER_TIMEOUT: "The provider didn't answer in time.",
  PROVIDER_UNREACHABLE: "The provider couldn't be reached.",
  PROVIDER_ERROR: "The provider returned an error.",
};

export function testResultMessage(result: ProviderTest): string {
  return result.ok
    ? `The key works (${result.latency_ms} ms).`
    : (result.error_code && PROBE_MESSAGE[result.error_code]) ||
        "The key didn't work.";
}

const CONFLICT =
  "This changed since you loaded it. Reload to see the current value.";

const MESSAGES: Record<string, string> = {
  SETTINGS_VERSION_CONFLICT: CONFLICT,
  LLM_CREDENTIAL_VERSION_CONFLICT: CONFLICT,
  SETTINGS_KEY_LOCKED:
    "This is fixed by the deployment and can't be changed here.",
  SETTINGS_RATE_LIMITED:
    "Too many changes in a short time. Wait a minute and try again.",
  LLM_USER_SETTINGS_DISABLED: "Your administrator has turned this off.",
  LLM_CREDENTIAL_INVALID: "That doesn't look like an API key.",
  LLM_CREDENTIAL_IN_USE:
    "This key is in use and nothing would replace it. Move the models off this provider first, or add another key.",
  LLM_CREDENTIAL_NOT_FOUND: "That key was already removed.",
  LLM_CREDENTIAL_STORAGE_UNCONFIGURED:
    "Keys can't be saved on this deployment yet. Ask your administrator.",
  CREDENTIAL_TRANSPORT_KEY_INVALID:
    "The key couldn't be sent securely. Reload the page and try again.",
  LLM_PROVIDER_INVALID: "That provider isn't available.",
};

/**
 * What to show for a failed write. A validation message from the server is
 * shown to admins (it names the setting); users get a plain sentence.
 */
export function errorMessage(
  error: unknown,
  scope: Scope,
  fallback: string,
): string {
  if (!(error instanceof ApiError)) return fallback;
  const known = MESSAGES[error.code];
  if (known) return known;
  if (error.code === "SETTINGS_INVALID_VALUE") {
    return scope === "admin" ? error.message : "That model can't be chosen.";
  }
  return fallback;
}
