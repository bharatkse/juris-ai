// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { SidebarSection } from "@/components/layout/sidebar-section";

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("SidebarSection", () => {
  it("toggles with keyboard and persists the collapsed state", () => {
    const { unmount } = render(
      <SidebarSection label="Pinned" collapsible storageKey="test-pinned">
        <p>Saved chat</p>
      </SidebarSection>,
    );
    const header = screen.getByRole("button", { name: "Pinned" });
    expect(header).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(header, { key: "Enter" });
    expect(header).toHaveAttribute("aria-expanded", "false");
    expect(localStorage.getItem("juris-sidebar-section:test-pinned")).toBe(
      "closed",
    );
    unmount();
    render(
      <SidebarSection label="Pinned" collapsible storageKey="test-pinned">
        <p>Saved chat</p>
      </SidebarSection>,
    );
    expect(screen.getByRole("button", { name: "Pinned" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("renders a non-collapsible header without a disclosure control", () => {
    render(
      <SidebarSection label="Chats and tasks" collapsible={false}>
        <p>Workspace A</p>
      </SidebarSection>,
    );
    expect(screen.queryByRole("button", { name: "Chats and tasks" })).toBeNull();
    expect(screen.getByText("Chats and tasks")).toBeVisible();
    expect(screen.getByText("Workspace A")).toBeVisible();
  });
});
