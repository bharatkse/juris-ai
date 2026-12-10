// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_WORKSPACE_ROUTE,
  LAST_WORKSPACE_ROUTE_KEY,
  readWorkspaceRoute,
  rememberWorkspaceRoute,
} from "./last-workspace-route";

afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

describe("last workspace route", () => {
  it("defaults to /app", () => {
    expect(readWorkspaceRoute()).toBe(DEFAULT_WORKSPACE_ROUTE);
  });

  it("remembers workspace routes only", () => {
    rememberWorkspaceRoute("/app/c/t1");
    expect(readWorkspaceRoute()).toBe("/app/c/t1");
    rememberWorkspaceRoute("/settings/profile");
    rememberWorkspaceRoute("//evil.example/app");
    expect(readWorkspaceRoute()).toBe("/app/c/t1");
    rememberWorkspaceRoute("/projects/p1");
    expect(readWorkspaceRoute()).toBe("/projects/p1");
  });

  it("ignores a tampered stored value", () => {
    sessionStorage.setItem(LAST_WORKSPACE_ROUTE_KEY, "https://evil.example");
    expect(readWorkspaceRoute()).toBe(DEFAULT_WORKSPACE_ROUTE);
  });

  it("falls back when storage throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });
    expect(() => rememberWorkspaceRoute("/library")).not.toThrow();
    expect(readWorkspaceRoute()).toBe(DEFAULT_WORKSPACE_ROUTE);
  });
});
