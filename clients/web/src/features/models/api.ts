import { apiFetch, jsonRequest } from "@/lib/api/client";
import type { components } from "@/types/openapi";

type Schemas = components["schemas"];

export type LLMSettings = Schemas["LLMSettingsResponse"];
export type LLMRole = Schemas["LLMRoleResponse"];
export type ProviderModels = Schemas["LLMProviderModelsResponse"];
export type ModelOption = Schemas["LLMModelResponse"];
export type UpdateLLMRole = Schemas["UpdateLLMRoleRequest"];
export type ProviderCredential = Schemas["ProviderCredentialResponse"];
export type CredentialKey = Schemas["CredentialKeyResponse"];
export type SetProviderCredential = Schemas["SetProviderCredentialRequest"];
export type ProviderTest = Schemas["ProviderTestResponse"];
export type UserProviderKeyPage = Schemas["UserProviderKeyPage"];
export type UserProviderKeyItem = Schemas["UserProviderKeyItem"];
export type UserLLMSettings = Schemas["UserLLMSettingsResponse"];
export type UserLLMRole = Schemas["UserLLMRoleResponse"];
export type RoleChoice = Schemas["LLMRoleChoice"];
export type UserProviderKey = Schemas["UserProviderKeyResponse"];

export type RoleName = "routing" | "query";
export type RoleProvider = LLMRole["provider"];
export type KeyedProvider = ProviderCredential["provider"];
export type ReasoningEffort = NonNullable<UpdateLLMRole["reasoning_effort"]>;

/** Whose settings a call acts on: the deployment's defaults, or the user's own. */
export type Scope = "admin" | "me";

const ADMIN = "/api/backend/admin/settings/llm";
const ME = "/api/backend/me/settings/llm";

const base = (scope: Scope) => (scope === "admin" ? ADMIN : ME);
const provider = (name: string) => encodeURIComponent(name);

// -- the deployment's defaults (admin) ----------------------------------------

export async function getLLMSettings(
  signal?: AbortSignal,
): Promise<LLMSettings> {
  return apiFetch<LLMSettings>(ADMIN, { signal });
}

export async function updateLLMRole(
  role: RoleName,
  body: UpdateLLMRole,
): Promise<LLMSettings> {
  return apiFetch<LLMSettings>(
    ADMIN,
    jsonRequest({ [role]: body }, { method: "PUT" }),
  );
}

export async function listProviderCredentials(
  signal?: AbortSignal,
): Promise<ProviderCredential[]> {
  return apiFetch<ProviderCredential[]>(`${ADMIN}/providers`, { signal });
}

export async function deleteProviderCredential(
  name: KeyedProvider,
  version: number,
): Promise<ProviderCredential> {
  return apiFetch<ProviderCredential>(
    `${ADMIN}/providers/${provider(name)}/credential?version=${version}`,
    { method: "DELETE" },
  );
}

export async function listUserKeys(
  query: { offset: number; limit: number },
  signal?: AbortSignal,
): Promise<UserProviderKeyPage> {
  const params = new URLSearchParams({
    offset: String(query.offset),
    limit: String(query.limit),
  });
  return apiFetch<UserProviderKeyPage>(
    `${ADMIN}/user-keys?${params.toString()}`,
    {
      signal,
    },
  );
}

export async function revokeUserKey(
  userId: string,
  name: KeyedProvider,
): Promise<void> {
  await apiFetch(
    `${ADMIN}/user-keys/${encodeURIComponent(userId)}/${provider(name)}`,
    { method: "DELETE" },
  );
}

// -- a user's own (me) --------------------------------------------------------

export async function getMyLLMSettings(
  signal?: AbortSignal,
): Promise<UserLLMSettings> {
  return apiFetch<UserLLMSettings>(ME, { signal });
}

export async function setMyRole(
  role: RoleName,
  body: UpdateLLMRole,
): Promise<UserLLMSettings> {
  return apiFetch<UserLLMSettings>(
    `${ME}/${role}`,
    jsonRequest(body, { method: "PUT" }),
  );
}

export async function deleteMyRole(
  role: RoleName,
  version: number,
): Promise<UserLLMSettings> {
  return apiFetch<UserLLMSettings>(`${ME}/${role}?version=${version}`, {
    method: "DELETE",
  });
}

export async function listMyProviderKeys(
  signal?: AbortSignal,
): Promise<UserProviderKey[]> {
  return apiFetch<UserProviderKey[]>(`${ME}/providers`, { signal });
}

export async function deleteMyProviderKey(
  name: KeyedProvider,
  version: number,
): Promise<UserLLMSettings> {
  return apiFetch<UserLLMSettings>(
    `${ME}/providers/${provider(name)}/credential?version=${version}`,
    { method: "DELETE" },
  );
}

// -- either scope -------------------------------------------------------------

/** The public key a provider key is encrypted to before it is sent. */
export async function getCredentialKey(scope: Scope): Promise<CredentialKey> {
  return apiFetch<CredentialKey>(`${base(scope)}/credential-key`);
}

/** Store a provider key, already encrypted: the body never holds the key. */
export async function setProviderKey(
  scope: Scope,
  name: KeyedProvider,
  body: SetProviderCredential,
): Promise<ProviderCredential | UserProviderKey> {
  return apiFetch<ProviderCredential | UserProviderKey>(
    `${base(scope)}/providers/${provider(name)}/credential`,
    jsonRequest(body, { method: "PUT" }),
  );
}

export async function testProviderKey(
  scope: Scope,
  name: KeyedProvider,
): Promise<ProviderTest> {
  return apiFetch<ProviderTest>(
    `${base(scope)}/providers/${provider(name)}/test`,
    {
      method: "POST",
    },
  );
}
