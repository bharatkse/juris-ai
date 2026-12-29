import { apiFetch, jsonRequest } from "@/lib/api/client";
import type { components } from "@/types/openapi";

type Schemas = components["schemas"];

export type Provider = Schemas["LLMProviderResponse"];
export type ProviderName = Provider["provider"];
export type ProviderModel = Schemas["ProviderModelResponse"];
export type UnavailableModel = Schemas["UnavailableModelResponse"];
export type KeyEncryption = Schemas["KeyEncryptionResponse"];
export type SetProviderKey = Schemas["SetProviderKeyRequest"];
export type CheckError = NonNullable<ProviderModel["status_detail"]>;
export type Defaults = Schemas["LLMDefaultsResponse"];
export type Default = Schemas["LLMDefaultResponse"];
export type FallbackReason = NonNullable<Default["fallback_reason"]>;
export type MySettings = Schemas["UserLLMSettingsResponse"];
export type MyRole = Schemas["UserLLMRoleResponse"];
export type MyProvider = Schemas["UserLLMProviderResponse"];
export type PickableModel = Schemas["UserLLMModelResponse"];
export type ReasoningEffort = NonNullable<
  Schemas["SetUserLLMRoleRequest"]["reasoning_effort"]
>;

/** routing: the planner; query: the agents that answer. */
export type RoleName = "routing" | "query";

/** A global default's model: a model id, or the provider's newest ready one. */
export const LATEST = "latest";

const ADMIN = "/api/backend/settings/llm";
const ME = "/api/backend/me/settings/llm";
const segment = (value: string) => encodeURIComponent(value);

// -- providers, their keys and models (manage_settings) ---------------------------

export async function listProviders(signal?: AbortSignal): Promise<Provider[]> {
  return apiFetch<Provider[]>(`${ADMIN}/providers`, { signal });
}

/** Fetch the provider's model list now; its new models are checked after. */
export async function syncProvider(provider: ProviderName): Promise<Provider> {
  return apiFetch<Provider>(`${ADMIN}/providers/${segment(provider)}/sync`, {
    method: "POST",
  });
}

/** Check a model again, in the background. */
export async function recheckModel(modelId: string): Promise<Provider> {
  return apiFetch<Provider>(`${ADMIN}/models/${segment(modelId)}/check`, {
    method: "POST",
  });
}

/** The public key a provider key is encrypted to before it is sent. */
export async function getKeyEncryption(): Promise<KeyEncryption> {
  return apiFetch<KeyEncryption>(`${ADMIN}/key-encryption`);
}

/** Store a provider key, already encrypted: the body never holds the key. */
export async function setProviderKey(
  provider: ProviderName,
  body: SetProviderKey,
): Promise<Provider> {
  return apiFetch<Provider>(
    `${ADMIN}/keys/${segment(provider)}`,
    jsonRequest(body, { method: "PUT" }),
  );
}

export async function removeProviderKey(
  provider: ProviderName,
): Promise<Provider> {
  return apiFetch<Provider>(`${ADMIN}/keys/${segment(provider)}`, {
    method: "DELETE",
  });
}

// -- global defaults (manage_settings) ----------------------------------------------

export async function getDefaults(signal?: AbortSignal): Promise<Defaults> {
  return apiFetch<Defaults>(`${ADMIN}/defaults`, { signal });
}

export async function setDefault(
  role: RoleName,
  body: { provider: ProviderName; model: string },
): Promise<Defaults> {
  return apiFetch<Defaults>(
    `${ADMIN}/defaults/${role}`,
    jsonRequest(body, { method: "PUT" }),
  );
}

// -- the user's own picks -----------------------------------------------------------

export async function getMySettings(signal?: AbortSignal): Promise<MySettings> {
  return apiFetch<MySettings>(ME, { signal });
}

/**
 * Pick a ready model for a role; null follows the global default. The
 * effort is one the model takes, or null for Auto (the model's default).
 */
export async function setRole(
  role: RoleName,
  modelId: string | null,
  reasoningEffort: ReasoningEffort | null = null,
): Promise<MySettings> {
  return apiFetch<MySettings>(
    `${ME}/roles/${role}`,
    jsonRequest(
      { model_id: modelId, reasoning_effort: reasoningEffort },
      { method: "PUT" },
    ),
  );
}
