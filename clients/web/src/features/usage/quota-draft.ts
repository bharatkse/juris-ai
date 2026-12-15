/**
 * The admin quota editor's draft: limits as text, where an empty field
 * means unlimited, converted to and from the quota settings on the wire.
 */
import type {
  QuotaSettings,
  QuotaWindow,
  UpdateQuotaSettings,
} from "@/features/usage/types";

/** The role every user falls back to; its row can't be removed. */
export const MEMBER_ROLE = "member";

export interface RoleLimitDraft {
  key: string;
  role: string;
  daily: string;
  weekly: string;
}

export interface UserOverrideDraft {
  key: string;
  userId: string;
  window: QuotaWindow;
  limit: string;
}

export interface QuotaDraft {
  limits: RoleLimitDraft[];
  overrides: UserOverrideDraft[];
}

let nextKey = 0;
export function draftKey(): string {
  nextKey += 1;
  return `row-${nextKey}`;
}

function limitText(value: number | null | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}

export function toDraft(settings: QuotaSettings): QuotaDraft {
  return {
    limits: settings.limits.map((row) => ({
      key: draftKey(),
      role: row.role,
      daily: limitText(row.daily_tokens),
      weekly: limitText(row.weekly_tokens),
    })),
    overrides: settings.user_overrides.map((row) => ({
      key: draftKey(),
      userId: row.user_id,
      window: row.quota_window,
      limit: limitText(row.limit),
    })),
  };
}

type Parsed<T> = { ok: true; value: T } | { ok: false; error: string };

function parseLimit(text: string, what: string): Parsed<number | null> {
  const trimmed = text.trim();
  if (trimmed === "") return { ok: true, value: null };
  if (!/^\d+$/u.test(trimmed)) {
    return {
      ok: false,
      error: `${what}: enter a whole number of tokens, or leave it empty for no limit.`,
    };
  }
  const value = Number(trimmed);
  if (!Number.isSafeInteger(value) || value < 1) {
    return { ok: false, error: `${what}: the limit must be at least 1 token.` };
  }
  return { ok: true, value };
}

/** The PUT body, or the first problem in the draft. */
export function fromDraft(
  draft: QuotaDraft,
  settings: QuotaSettings,
): Parsed<UpdateQuotaSettings> {
  const roles = new Set<string>();
  const limits: UpdateQuotaSettings["limits"] = [];
  for (const row of draft.limits) {
    const role = row.role.trim();
    if (role === "")
      return { ok: false, error: "Every role row needs a role name." };
    if (roles.has(role))
      return { ok: false, error: `The role ${role} is listed twice.` };
    roles.add(role);
    const daily = parseLimit(row.daily, `${role}, daily`);
    if (!daily.ok) return daily;
    const weekly = parseLimit(row.weekly, `${role}, weekly`);
    if (!weekly.ok) return weekly;
    limits.push({
      role,
      daily_tokens: daily.value,
      weekly_tokens: weekly.value,
    });
  }
  if (!roles.has(MEMBER_ROLE)) {
    return { ok: false, error: `The ${MEMBER_ROLE} role must have a row.` };
  }

  const seen = new Set<string>();
  const overrides: UpdateQuotaSettings["user_overrides"] = [];
  for (const row of draft.overrides) {
    const userId = row.userId.trim();
    if (userId === "")
      return { ok: false, error: "Every user row needs a user ID." };
    const pair = `${userId}/${row.window}`;
    if (seen.has(pair)) {
      return { ok: false, error: `User ${userId} has two ${row.window} rows.` };
    }
    seen.add(pair);
    const limit = parseLimit(row.limit, `User ${userId}, ${row.window}`);
    if (!limit.ok) return limit;
    overrides.push({
      user_id: userId,
      quota_window: row.window,
      limit: limit.value,
    });
  }

  return {
    ok: true,
    value: {
      limits,
      limits_version: settings.limits_version,
      user_overrides: overrides,
      user_overrides_version: settings.user_overrides_version,
    },
  };
}
