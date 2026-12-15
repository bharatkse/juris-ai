import { describe, expect, it } from "vitest";

import {
  isSettingsPageHidden,
  isSettingsPathActive,
  visibleSettingsNav,
} from "@/features/settings/nav";
import { profileMenuItems } from "@/features/settings/profile-menu-items";

describe("settings navigation", () => {
  it("hides permissions without the capability", () => {
    const items = visibleSettingsNav({ admin: false, permissions: false });
    expect(items.map((item) => item.id)).not.toContain("permissions");
  });

  it("always lists Help; gates Admin", () => {
    const ids = (admin: boolean, permissions: boolean) =>
      visibleSettingsNav({ admin, permissions }).map((item) => item.id);
    expect(ids(false, false)).toContain("help");
    expect(ids(false, false)).not.toContain("admin");
    expect(ids(true, true)).toEqual(expect.arrayContaining(["help", "admin"]));
  });

  it("leaves hidden pages out even with every capability", () => {
    const ids = visibleSettingsNav({
      admin: true,
      permissions: true,
      manageSettings: true,
    }).map((item) => item.id);
    for (const hidden of [
      "notifications",
      "integrations",
      "permissions",
      "api-keys",
    ] as const) {
      expect(isSettingsPageHidden(hidden)).toBe(true);
      expect(ids).not.toContain(hidden);
    }
  });

  it("lists Models for admins, and for users only while they may choose models or keys", () => {
    const listed = (flags: {
      manageSettings?: boolean;
      llmUserOverrides?: boolean;
      llmUserApiKeys?: boolean;
    }) =>
      visibleSettingsNav({ admin: false, permissions: false, ...flags })
        .map((item) => item.id)
        .includes("models");
    expect(listed({})).toBe(false);
    expect(
      listed({
        manageSettings: false,
        llmUserOverrides: false,
        llmUserApiKeys: false,
      }),
    ).toBe(false);
    expect(listed({ manageSettings: true })).toBe(true);
    expect(listed({ llmUserOverrides: true })).toBe(true);
    expect(listed({ llmUserApiKeys: true })).toBe(true);
  });

  it("marks gated items active on their own routes", () => {
    expect(isSettingsPathActive("/settings/admin", "/settings/admin")).toBe(true);
    expect(
      isSettingsPathActive("/settings/permissions", "/settings/permissions"),
    ).toBe(true);
    expect(isSettingsPathActive("/settings/administer", "/settings/admin")).toBe(
      false,
    );
  });

  it("marks memory nested routes active", () => {
    expect(isSettingsPathActive("/settings/memory/abc", "/settings/memory")).toBe(
      true,
    );
    expect(isSettingsPathActive("/settings/profile", "/settings/memory")).toBe(
      false,
    );
  });
});

describe("profile menu items", () => {
  it("hides admin and permissions by default", () => {
    const ids = profileMenuItems({ admin: false, permissions: false }).map(
      (item) => item.id,
    );
    expect(ids).not.toContain("admin");
    expect(ids).not.toContain("permissions");
    expect(ids).toContain("settings");
    expect(ids).toContain("memory");
  });

  it("shows Admin when allowed; hidden pages stay out", () => {
    const ids = profileMenuItems({ admin: true, permissions: true }).map(
      (item) => item.id,
    );
    expect(ids).toContain("admin");
    expect(ids).not.toContain("permissions");
    expect(ids).not.toContain("integrations");
  });
});
