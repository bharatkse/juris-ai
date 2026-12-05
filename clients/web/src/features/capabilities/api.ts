import { apiFetch } from "@/lib/api/client";
import type { components } from "@/types/openapi";

export type ServerCapabilities = components["schemas"]["CapabilitiesResponse"];

export async function getCapabilities(
  signal?: AbortSignal,
): Promise<ServerCapabilities> {
  return apiFetch<ServerCapabilities>("/api/backend/capabilities", { signal });
}
