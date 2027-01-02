import { apiFetch } from "@/lib/api/client";
import { CONNECTION_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import type { GmailDisconnected, GmailStatus } from "@/types/api";

const GMAIL = "/api/backend/connections/gmail";

export function getGmailStatus(signal?: AbortSignal): Promise<GmailStatus> {
  return apiFetch<GmailStatus>(GMAIL, {
    signal,
    cache: "no-store",
    timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
  });
}

/** Google's page, to send the browser to. */
export function startGmail(): Promise<{ url: string }> {
  return apiFetch<{ url: string }>("/api/connections/gmail/start", {
    method: "POST",
    timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
  });
}

export function disconnectGmail(): Promise<GmailDisconnected> {
  return apiFetch<GmailDisconnected>(GMAIL, {
    method: "DELETE",
    timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
  });
}
