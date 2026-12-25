// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TabList, TabPanel } from "./tabs";

const ITEMS = [
  { id: "overview", label: "Overview", href: "/settings/usage?tab=overview" },
  { id: "today", label: "Today", href: "/settings/usage?tab=today" },
  { id: "limits", label: "Limits", href: "/settings/usage?tab=limits" },
];

afterEach(cleanup);

function renderTabs(onActivate = vi.fn()) {
  render(
    <>
      <TabList
        items={ITEMS}
        selectedId="overview"
        label="Usage sections"
        idBase="t"
        onActivate={(item, event) => {
          event.preventDefault();
          onActivate(item.id);
        }}
      />
      <TabPanel idBase="t" selectedId="overview">
        Overview content
      </TabPanel>
    </>,
  );
  return onActivate;
}

describe("TabList", () => {
  it("wires tablist, tab and tabpanel roles", () => {
    renderTabs();
    expect(
      screen.getByRole("tablist", { name: "Usage sections" }),
    ).toBeInTheDocument();
    const overview = screen.getByRole("tab", { name: "Overview" });
    expect(overview).toHaveAttribute("aria-selected", "true");
    expect(overview).toHaveAttribute("href", "/settings/usage?tab=overview");
    const panel = screen.getByRole("tabpanel", { name: "Overview" });
    expect(overview).toHaveAttribute("aria-controls", panel.id);
    expect(screen.getByRole("tab", { name: "Today" })).toHaveAttribute(
      "aria-selected",
      "false",
    );
  });

  it("keeps only the selected tab in the Tab order", () => {
    renderTabs();
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute(
      "tabindex",
      "0",
    );
    expect(screen.getByRole("tab", { name: "Today" })).toHaveAttribute(
      "tabindex",
      "-1",
    );
    expect(screen.getByRole("tab", { name: "Limits" })).toHaveAttribute(
      "tabindex",
      "-1",
    );
  });

  it("moves focus with the arrow keys, Home and End, wrapping around", () => {
    renderTabs();
    const [overview, today, limits] = screen.getAllByRole("tab");
    overview.focus();
    fireEvent.keyDown(overview, { key: "ArrowRight" });
    expect(today).toHaveFocus();
    fireEvent.keyDown(today, { key: "End" });
    expect(limits).toHaveFocus();
    fireEvent.keyDown(limits, { key: "ArrowRight" });
    expect(overview).toHaveFocus();
    fireEvent.keyDown(overview, { key: "ArrowLeft" });
    expect(limits).toHaveFocus();
    fireEvent.keyDown(limits, { key: "Home" });
    expect(overview).toHaveFocus();
  });

  it("opens a tab on click or Space, not on focus", () => {
    const onActivate = renderTabs();
    const today = screen.getByRole("tab", { name: "Today" });
    fireEvent.keyDown(screen.getByRole("tab", { name: "Overview" }), {
      key: "ArrowRight",
    });
    expect(onActivate).not.toHaveBeenCalled();
    fireEvent.keyDown(today, { key: " " });
    expect(onActivate).toHaveBeenLastCalledWith("today");
    fireEvent.click(screen.getByRole("tab", { name: "Limits" }));
    expect(onActivate).toHaveBeenLastCalledWith("limits");
  });

  it("does nothing on the selected tab", () => {
    const onActivate = renderTabs();
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect(onActivate).not.toHaveBeenCalled();
  });
});
