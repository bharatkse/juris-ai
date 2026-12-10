// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ pathname: "/settings/help" }));
vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/features/capabilities/queries", () => ({
  useCapabilities: () => ({ data: { can_manage_settings: false } }),
}));

import { LAST_WORKSPACE_ROUTE_KEY } from "@/lib/last-workspace-route";
import { SettingsNav } from "./settings-nav";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

describe("SettingsNav", () => {
  it("returns to the last workspace route of this tab", async () => {
    sessionStorage.setItem(LAST_WORKSPACE_ROUTE_KEY, "/projects/p1");
    render(<SettingsNav />);
    await waitFor(() =>
      expect(screen.getByRole("link", { name: "Back to chat" })).toHaveAttribute(
        "href",
        "/projects/p1",
      ),
    );
  });

  it("defaults Back to chat to /app", () => {
    render(<SettingsNav />);
    expect(screen.getByRole("link", { name: "Back to chat" })).toHaveAttribute(
      "href",
      "/app",
    );
  });

  it("lists Help and highlights it when active", () => {
    render(<SettingsNav />);
    const help = screen.getByRole("link", { name: "Help" });
    expect(help).toHaveAttribute("aria-current", "page");
  });
});
