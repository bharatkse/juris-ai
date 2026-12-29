import { apiFetch, jsonRequest } from "@/lib/api/client";
import type { components } from "@/types/openapi";

export type SystemSetting = components["schemas"]["SystemSettingResponse"];
/**
 * A setting's value: boolean, number, string or null, per `value_type`.
 * Local: the backend types it as `Any` (one field, several value types).
 */
export type SystemSettingValue = boolean | number | string | null;
/** A value to write: also an object, for the JSON settings (e.g. llm.user_allowed_models). */
export type SystemSettingInput =
  SystemSettingValue | { [key: string]: unknown };
export type LocalLLMTestResult = components["schemas"]["TestLocalLLMResponse"];

const ENDPOINT = "/api/backend/admin/settings";

export async function listSystemSettings(
  signal?: AbortSignal,
): Promise<SystemSetting[]> {
  return apiFetch<SystemSetting[]>(ENDPOINT, { signal });
}

export async function updateSystemSetting(
  key: string,
  value: SystemSettingInput,
  version: number,
): Promise<SystemSetting> {
  return apiFetch<SystemSetting>(
    `${ENDPOINT}/${encodeURIComponent(key)}`,
    jsonRequest({ value, version }, { method: "PATCH" }),
  );
}

export async function resetSystemSetting(
  key: string,
  version: number,
): Promise<SystemSetting> {
  return apiFetch<SystemSetting>(
    `${ENDPOINT}/${encodeURIComponent(key)}?version=${version}`,
    { method: "DELETE" },
  );
}

export async function testLocalLLM(
  baseUrl?: string,
  model?: string,
): Promise<LocalLLMTestResult> {
  return apiFetch<LocalLLMTestResult>(
    `${ENDPOINT}/test-local-llm`,
    jsonRequest(
      { base_url: baseUrl || null, model: model || null },
      { method: "POST" },
    ),
  );
}
