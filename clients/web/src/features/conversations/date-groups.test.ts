import { describe, expect, it } from "vitest";

import { groupByDate } from "@/features/conversations/date-groups";

const now = new Date(2026, 8, 15, 12, 0).getTime(); // 15 Sep, local noon

function at(day: number, hour = 10) {
  return {
    id: `${day}-${hour}`,
    updated_at: new Date(2026, 8, day, hour).toISOString(),
  };
}

describe("groupByDate", () => {
  it("groups by local day: today, yesterday, the 7 days before, then older", () => {
    const groups = groupByDate(
      [
        at(15, 11),
        at(15, 0),
        at(14, 23),
        at(10),
        at(8, 0),
        at(7, 23),
        { id: "bad", updated_at: "?" },
      ],
      now,
    );
    expect(
      groups.map((group) => [group.label, group.items.map((item) => item.id)]),
    ).toEqual([
      ["Today", ["15-11", "15-0"]],
      ["Yesterday", ["14-23"]],
      ["Previous 7 days", ["10-10", "8-0"]],
      ["Older", ["7-23", "bad"]],
    ]);
  });

  it("leaves out empty groups", () => {
    expect(groupByDate([at(1)], now).map((group) => group.label)).toEqual([
      "Older",
    ]);
    expect(groupByDate([], now)).toEqual([]);
  });
});
