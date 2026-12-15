/**
 * Formatting for usage meters and reset times. Times are shown in the
 * viewer's own time zone; the server sends `resets_at` as an instant.
 */
import type { QuotaWindow } from "@/features/usage/types";

const WINDOW_NAMES: Record<QuotaWindow, string> = {
  daily: "daily",
  weekly: "weekly",
};

export function windowName(window: QuotaWindow): string {
  return WINDOW_NAMES[window];
}

function sameLocalDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

/**
 * "at 5:30 AM" when the reset falls later today, otherwise
 * "on Mon, 22 Dec at 12:00 AM" (locale order). Empty for an invalid time.
 */
export function formatResetTime(iso: string, now: Date = new Date()): string {
  const resetsAt = new Date(iso);
  if (!Number.isFinite(resetsAt.getTime())) return "";
  const time = new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(resetsAt);
  if (sameLocalDay(resetsAt, now)) return `at ${time}`;
  const day = new Intl.DateTimeFormat(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
  }).format(resetsAt);
  return `on ${day} at ${time}`;
}

export function formatTokens(value: number): string {
  return new Intl.NumberFormat(undefined).format(value);
}

/** Whole percent of the limit used, capped at 100; null without a limit. */
export function percentUsed(
  used: number,
  limit: number | null | undefined,
): number | null {
  if (limit === null || limit === undefined || limit <= 0) return null;
  return Math.min(100, Math.floor((used / limit) * 100));
}
