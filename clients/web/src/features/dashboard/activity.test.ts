import { describe, expect, it } from "vitest";

import { activityByDay, sortByUpdated } from "./activity";

const at = (y: number, m: number, d: number, h = 12) =>
  new Date(y, m - 1, d, h).toISOString();

describe("sortByUpdated", () => {
  it("orders newest first and puts bad dates last", () => {
    const items = [
      { id: "a", updated_at: at(2026, 9, 10) },
      { id: "b", updated_at: "not a date" },
      { id: "c", updated_at: at(2026, 9, 14) },
    ];
    expect(sortByUpdated(items).map((item) => item.id)).toEqual(["c", "a", "b"]);
  });
});

describe("activityByDay", () => {
  const now = new Date(2026, 8, 15, 18).getTime();

  it("returns seven days, today first, with zero counts", () => {
    const days = activityByDay([], now);
    expect(days).toHaveLength(7);
    expect(days[0]?.label).toBe("Today");
    expect(days[1]?.label).toBe("Yesterday");
    expect(days.every((day) => day.count === 0)).toBe(true);
  });

  it("counts each chat once, on its last-updated local day", () => {
    const days = activityByDay(
      [
        { updated_at: at(2026, 9, 15, 9) },
        { updated_at: at(2026, 9, 15, 1) },
        { updated_at: at(2026, 9, 14) },
        { updated_at: at(2026, 9, 9) },
        { updated_at: at(2026, 9, 1) },
        { updated_at: at(2026, 9, 16) },
        { updated_at: "bad" },
      ],
      now,
    );
    expect(days.map((day) => day.count)).toEqual([2, 1, 0, 0, 0, 0, 1]);
  });
});
