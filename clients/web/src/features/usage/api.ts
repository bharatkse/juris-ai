import { apiFetch, jsonRequest } from "@/lib/api/client";
import type {
  MyTokenUsage,
  QuotaReset,
  QuotaResetWindow,
  QuotaSettings,
  QuotaWindow,
  UpdateQuotaSettings,
  UserTokenTotalList,
} from "@/features/usage/types";

export async function getMyUsage(signal?: AbortSignal): Promise<MyTokenUsage> {
  return apiFetch<MyTokenUsage>("/api/backend/me/usage", { signal });
}

export interface UserUsageQuery {
  window: QuotaWindow;
  /** A day in the window, YYYY-MM-DD; omitted: today. */
  date?: string;
  offset: number;
  limit: number;
}

export async function listUserUsage(
  query: UserUsageQuery,
  signal?: AbortSignal,
): Promise<UserTokenTotalList> {
  const params = new URLSearchParams({
    quota_window: query.window,
    offset: String(query.offset),
    limit: String(query.limit),
  });
  if (query.date) params.set("date", query.date);
  return apiFetch<UserTokenTotalList>(
    `/api/backend/admin/usage/users?${params.toString()}`,
    { signal },
  );
}

export async function getQuotaSettings(
  signal?: AbortSignal,
): Promise<QuotaSettings> {
  return apiFetch<QuotaSettings>("/api/backend/admin/settings/quota", {
    signal,
  });
}

export async function updateQuotaSettings(
  body: UpdateQuotaSettings,
): Promise<QuotaSettings> {
  return apiFetch<QuotaSettings>(
    "/api/backend/admin/settings/quota",
    jsonRequest(body, { method: "PUT" }),
  );
}

/** Zero a user's current window(s); their per-call history is kept. */
export async function resetUserUsage({
  userId,
  window,
}: {
  userId: string;
  window: QuotaResetWindow;
}): Promise<QuotaReset> {
  const params = new URLSearchParams({ quota_window: window });
  return apiFetch<QuotaReset>(
    `/api/backend/admin/usage/users/${encodeURIComponent(userId)}/reset?${params.toString()}`,
    { method: "POST" },
  );
}
