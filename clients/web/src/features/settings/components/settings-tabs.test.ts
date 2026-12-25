import { describe, expect, it } from "vitest";

import { selectedTab } from "./settings-tabs";

const TABS = [{ id: "overview" }, { id: "today" }, { id: "limits" }];

describe("selectedTab", () => {
  it("opens the tab ?tab= names", () => {
    expect(selectedTab(TABS, "today")?.id).toBe("today");
  });

  it("defaults to the first tab when ?tab= is absent, unknown or not listed", () => {
    expect(selectedTab(TABS, null)?.id).toBe("overview");
    expect(selectedTab(TABS, "nope")?.id).toBe("overview");
    expect(selectedTab(TABS.slice(0, 2), "limits")?.id).toBe("overview");
  });
});
