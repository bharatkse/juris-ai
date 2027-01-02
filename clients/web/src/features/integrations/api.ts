import { apiFetch } from "@/lib/api/client";
import { CONNECTION_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import type { Disconnected, Integrations } from "@/types/api";

export function getIntegrations(signal?: AbortSignal): Promise<Integrations> {
  return apiFetch<Integrations>("/api/backend/connections", {
    signal,
    cache: "no-store",
    timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
  });
}

/** The vendor's page, to send the browser to. */
export function startConnecting(integration: string): Promise<{ url: string }> {
  return apiFetch<{ url: string }>(`/api/connections/${integration}/start`, {
    method: "POST",
    timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
  });
}

export function disconnect(integration: string): Promise<Disconnected> {
  return apiFetch<Disconnected>(`/api/backend/connections/${integration}`, {
    method: "DELETE",
    timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
  });
}
