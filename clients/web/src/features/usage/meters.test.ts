import { describe, expect, it } from "vitest";

import {
  composerUsage,
  fromUsageWarning,
  mergeWindowStatus,
} from "@/features/usage/meters";
import type { MyTokenUsage } from "@/features/usage/types";

const NOW = Date.parse("2026-12-15T10:00:00Z");
const TONIGHT = "2026-12-15T18:30:00Z";
const NEXT_WEEK = "2026-12-20T18:30:00Z";

function usage(
  daily: number,
  weekly: number,
  limits = { daily: 1000, weekly: 5000 },
): MyTokenUsage {
  return {
    daily: { used: daily, limit: limits.daily, resets_at: TONIGHT },
    weekly: { used: weekly, limit: limits.weekly, resets_at: NEXT_WEEK },
    today_queries: [],
    today_query_count: 0,
  };
}

describe("composerUsage", () => {
  it("is quiet below 80% and before the meters load", () => {
    expect(composerUsage(usage(799, 100), NOW)).toEqual({
      locked: null,
      warning: null,
    });
    expect(composerUsage(undefined, NOW)).toEqual({
      locked: null,
      warning: null,
    });
  });

  it("warns from 80% with the window most used relative to its limit", () => {
    const result = composerUsage(usage(800, 4900), NOW);
    expect(result.locked).toBeNull();
    expect(result.warning).toMatchObject({
      window: "weekly",
      used: 4900,
      limit: 5000,
    });
  });

  it("locks on a used-up window; of two, the one that resets last", () => {
    expect(composerUsage(usage(1000, 100), NOW).locked).toMatchObject({
      window: "daily",
    });
    expect(composerUsage(usage(1000, 5000), NOW).locked).toMatchObject({
      window: "weekly",
      resetsAt: NEXT_WEEK,
    });
  });

  it("ignores unlimited windows and windows whose reset has passed", () => {
    const unlimited = {
      ...usage(5000, 5000),
      daily: { used: 5000, limit: null, resets_at: TONIGHT },
    };
    expect(composerUsage(unlimited, NOW).locked).toMatchObject({
      window: "weekly",
    });
    expect(
      composerUsage(usage(1000, 0), Date.parse(TONIGHT) + 1).locked,
    ).toBeNull();
  });
});

describe("mergeWindowStatus", () => {
  it("keeps the higher count within the same window", () => {
    const merged = mergeWindowStatus(
      usage(700, 0),
      fromUsageWarning({
        quota_window: "daily",
        used: 850,
        limit: 1000,
        resets_at: TONIGHT,
      }),
    );
    expect(merged.daily).toEqual({
      used: 850,
      limit: 1000,
      resets_at: TONIGHT,
    });
    expect(
      mergeWindowStatus(
        usage(900, 0),
        fromUsageWarning({
          quota_window: "daily",
          used: 850,
          limit: 1000,
          resets_at: TONIGHT,
        }),
      ).daily.used,
    ).toBe(900);
  });

  it("starts over when the update belongs to a later window", () => {
    const tomorrow = "2026-12-16T18:30:00Z";
    const merged = mergeWindowStatus(
      usage(990, 0),
      fromUsageWarning({
        quota_window: "daily",
        used: 820,
        limit: 1000,
        resets_at: tomorrow,
      }),
    );
    expect(merged.daily).toEqual({
      used: 820,
      limit: 1000,
      resets_at: tomorrow,
    });
  });
});
