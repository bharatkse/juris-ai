import type { Conversation } from "@/types/api";

export const DASHBOARD_RECENT_LIMIT = 5;
export const DASHBOARD_PROJECT_LIMIT = 4;
export const ACTIVITY_DAYS = 7;

function timeOf(iso: string): number {
  const time = new Date(iso).getTime();
  return Number.isFinite(time) ? time : Number.NEGATIVE_INFINITY;
}

/** Newest first by `updated_at`; unparsable dates sort last. */
export function sortByUpdated<T extends { updated_at: string }>(
  items: readonly T[],
): T[] {
  return [...items].sort((a, b) => timeOf(b.updated_at) - timeOf(a.updated_at));
}

export interface ActivityDay {
  /** Local midnight of the day, ms since epoch. */
  start: number;
  label: string;
  count: number;
}

function localMidnight(time: number): number {
  const date = new Date(time);
  date.setHours(0, 0, 0, 0);
  return date.getTime();
}

function dayLabel(start: number, index: number): string {
  if (index === 0) return "Today";
  if (index === 1) return "Yesterday";
  return new Intl.DateTimeFormat(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
  }).format(start);
}

/**
 * Chats per day for the last `days` local days (today first), counted by
 * `updated_at` only: a chat counts once, on the day it was last active. The
 * API has no per-message activity feed, so this is all it can say.
 */
export function activityByDay(
  conversations: readonly Pick<Conversation, "updated_at">[],
  now = Date.now(),
  days = ACTIVITY_DAYS,
): ActivityDay[] {
  const today = localMidnight(now);
  const result: ActivityDay[] = [];
  for (let index = 0; index < days; index += 1) {
    const date = new Date(today);
    date.setDate(date.getDate() - index);
    const start = date.getTime();
    result.push({ start, label: dayLabel(start, index), count: 0 });
  }
  for (const conversation of conversations) {
    const time = timeOf(conversation.updated_at);
    if (!Number.isFinite(time) || time > now) continue;
    const day = result.find((entry) => entry.start === localMidnight(time));
    if (day) day.count += 1;
  }
  return result;
}
