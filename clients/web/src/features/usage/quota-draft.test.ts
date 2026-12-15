import { describe, expect, it } from "vitest";

import { fromDraft, toDraft } from "@/features/usage/quota-draft";
import type { QuotaSettings } from "@/features/usage/types";

const SETTINGS: QuotaSettings = {
  limits: [
    { role: "member", daily_tokens: 200000, weekly_tokens: 1000000 },
    { role: "admin" },
  ],
  limits_version: 3,
  user_overrides: [
    { user_id: "u-1", quota_window: "daily" },
    { user_id: "u-2", quota_window: "weekly", limit: 50 },
  ],
  user_overrides_version: 0,
  locked: false,
};

describe("quota draft", () => {
  it("round-trips the settings, an empty field meaning no limit", () => {
    const draft = toDraft(SETTINGS);
    expect(draft.limits[1]).toMatchObject({
      role: "admin",
      daily: "",
      weekly: "",
    });
    expect(fromDraft(draft, SETTINGS)).toEqual({
      ok: true,
      value: {
        limits: [
          { role: "member", daily_tokens: 200000, weekly_tokens: 1000000 },
          { role: "admin", daily_tokens: null, weekly_tokens: null },
        ],
        limits_version: 3,
        user_overrides: [
          { user_id: "u-1", quota_window: "daily", limit: null },
          { user_id: "u-2", quota_window: "weekly", limit: 50 },
        ],
        user_overrides_version: 0,
      },
    });
  });

  it("refuses non-numbers, zero, duplicates and a missing member row", () => {
    const draft = toDraft(SETTINGS);
    const withLimit = (daily: string) => ({
      ...draft,
      limits: draft.limits.map((row, index) =>
        index === 0 ? { ...row, daily } : row,
      ),
    });
    expect(fromDraft(withLimit("1.5"), SETTINGS).ok).toBe(false);
    expect(fromDraft(withLimit("0"), SETTINGS).ok).toBe(false);
    expect(fromDraft(withLimit("-3"), SETTINGS).ok).toBe(false);
    expect(
      fromDraft({ ...draft, limits: [draft.limits[1]] }, SETTINGS),
    ).toMatchObject({
      ok: false,
      error: "The member role must have a row.",
    });
    expect(
      fromDraft(
        {
          ...draft,
          limits: [...draft.limits, { ...draft.limits[1], key: "x" }],
        },
        SETTINGS,
      ),
    ).toMatchObject({ ok: false, error: "The role admin is listed twice." });
    expect(
      fromDraft(
        {
          ...draft,
          overrides: [...draft.overrides, { ...draft.overrides[0], key: "y" }],
        },
        SETTINGS,
      ),
    ).toMatchObject({ ok: false, error: "User u-1 has two daily rows." });
  });
});
