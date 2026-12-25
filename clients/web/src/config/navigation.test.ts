import { describe, expect, it } from "vitest";

import {
  allNavEntries,
  ICONS,
  profileMenuItems,
  SETTINGS_NAV,
  WORK_NAV,
} from "@/config/navigation";

describe("navigation config", () => {
  it("gives every work, settings, and profile item an icon and label", () => {
    for (const item of allNavEntries()) {
      expect(item.label.trim().length).toBeGreaterThan(0);
      expect(ICONS[item.icon]).toBeTruthy();
    }
    for (const item of profileMenuItems({ admin: true, permissions: true })) {
      expect(item.label.trim().length).toBeGreaterThan(0);
      expect(ICONS[item.icon]).toBeTruthy();
    }
    expect(WORK_NAV).toHaveLength(5);
    expect(WORK_NAV.map((item) => item.id)).toEqual([
      "new-chat",
      "search",
      "library",
      "matters",
      "chambers",
    ]);
    const chambers = WORK_NAV.find((item) => item.id === "chambers");
    expect(chambers?.href).toBe("/chambers");
    expect(chambers?.match("/chambers")).toBe(true);
    expect(chambers?.match("/app")).toBe(false);
    expect(SETTINGS_NAV.map((item) => item.id)).toContain("appearance");
    expect(WORK_NAV.find((item) => item.id === "matters")?.href).toBe(
      "/matters",
    );
    expect(
      WORK_NAV.find((item) => item.id === "matters")?.match("/matters/abc"),
    ).toBe(true);
    expect(WORK_NAV.some((item) => item.label === "Plans")).toBe(false);
    expect(WORK_NAV.find((item) => item.id === "library")?.href).toBe(
      "/library",
    );
    expect(SETTINGS_NAV.length).toBeGreaterThan(0);
  });
});
