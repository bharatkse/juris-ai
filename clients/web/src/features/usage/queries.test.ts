// @vitest-environment jsdom

import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  recordTurnUsage,
  recordUsageLimit,
  usageKeys,
} from "@/features/usage/queries";
import type { MyTokenUsage } from "@/features/usage/types";
import { ApiError } from "@/lib/api/errors";

const TONIGHT = "2026-12-15T18:30:00Z";

function mine(dailyUsed: number): MyTokenUsage {
  return {
    daily: { used: dailyUsed, limit: 1000, resets_at: TONIGHT },
    weekly: { used: 0, limit: null, resets_at: "2026-12-20T18:30:00Z" },
    today_queries: [],
    today_query_count: 0,
  };
}

describe("usage cache updates", () => {
  let client: QueryClient;

  beforeEach(() => {
    vi.useFakeTimers();
    client = new QueryClient();
  });
  afterEach(() => {
    vi.useRealTimers();
    client.clear();
  });

  it("merges a turn's warning at once and refetches after the counters settle", () => {
    client.setQueryData(usageKeys.mine(), mine(100));
    const invalidate = vi.spyOn(client, "invalidateQueries");

    recordTurnUsage(client, {
      quota_window: "daily",
      used: 850,
      limit: 1000,
      resets_at: TONIGHT,
    });

    expect(
      client.getQueryData<MyTokenUsage>(usageKeys.mine())?.daily.used,
    ).toBe(850);
    expect(invalidate).not.toHaveBeenCalled();
    vi.advanceTimersByTime(2_000);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: usageKeys.mine() });
  });

  it("locks on a usage-limit error and ignores other errors", () => {
    client.setQueryData(usageKeys.mine(), mine(100));
    recordUsageLimit(
      client,
      new ApiError({
        code: "RATE_LIMIT_EXCEEDED",
        message: "x",
        httpStatus: 429,
      }),
    );
    expect(
      client.getQueryData<MyTokenUsage>(usageKeys.mine())?.daily.used,
    ).toBe(100);

    recordUsageLimit(
      client,
      new ApiError({
        code: "USAGE_LIMIT_REACHED",
        message: "x",
        httpStatus: 429,
        usageLimit: {
          quotaWindow: "daily",
          used: 1002,
          limit: 1000,
          resetsAt: TONIGHT,
        },
      }),
    );
    expect(
      client.getQueryData<MyTokenUsage>(usageKeys.mine())?.daily.used,
    ).toBe(1002);
  });
});
