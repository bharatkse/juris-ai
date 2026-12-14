import { describe, expect, it } from "vitest";

import { HIDDEN_SETTINGS_PAGE_IDS, isHiddenSettingsPath } from "@/config/hidden-pages";
import { HIDDEN_SETTINGS_PAGES, SETTINGS_NAV } from "@/config/navigation";

describe("hidden settings pages", () => {
  it("matches each hidden page and the paths below it, nothing else", () => {
    for (const id of HIDDEN_SETTINGS_PAGE_IDS) {
      expect(isHiddenSettingsPath(`/settings/${id}`)).toBe(true);
      expect(isHiddenSettingsPath(`/settings/${id}/more`)).toBe(true);
    }
    expect(isHiddenSettingsPath("/settings/profile")).toBe(false);
    expect(isHiddenSettingsPath("/settings/help")).toBe(false);
    expect(isHiddenSettingsPath("/settings/api-keys-extra")).toBe(false);
  });

  it("uses each hidden page's nav path", () => {
    const hidden = SETTINGS_NAV.filter((item) => HIDDEN_SETTINGS_PAGES.has(item.id));
    expect(hidden.map((item) => item.href).sort()).toEqual(
      HIDDEN_SETTINGS_PAGE_IDS.map((id) => `/settings/${id}`).sort(),
    );
  });
});
