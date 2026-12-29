import { describe, expect, it } from "vitest";

import { formatResetTime, percentUsed } from "@/features/usage/format";

describe("usage formatting", () => {
  it("shows only the time for a reset later today", () => {
    const now = new Date(2026, 11, 15, 9, 0);
    expect(
      formatResetTime(new Date(2026, 11, 15, 23, 30).toISOString(), now),
    ).toMatch(/^at /u);
  });

  it("adds the day for a reset on another day", () => {
    const now = new Date(2026, 11, 15, 9, 0);
    const text = formatResetTime(
      new Date(2026, 11, 21, 0, 0).toISOString(),
      now,
    );
    expect(text).toMatch(/^on .+ at /u);
    expect(text).toContain("21");
  });

  it("is empty for an invalid time", () => {
    expect(formatResetTime("soon")).toBe("");
  });

  it("rounds the percent down, caps it at 100 and has none without a limit", () => {
    expect(percentUsed(799, 1000)).toBe(79);
    expect(percentUsed(1500, 1000)).toBe(100);
    expect(percentUsed(10, null)).toBeNull();
    expect(percentUsed(10, undefined)).toBeNull();
  });
});
