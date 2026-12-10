// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { useRailTooltip } from "@/components/layout/rail-tooltip";

function Rail({ enabled }: { enabled: boolean }) {
  const { handlers, tooltip } = useRailTooltip(enabled);
  return (
    <aside {...handlers}>
      <button type="button" data-rail-tip="Projects" aria-label="Projects" />
      {tooltip}
    </aside>
  );
}

afterEach(cleanup);

describe("useRailTooltip", () => {
  it("shows the label in a portal on hover and focus, and hides it on leave", () => {
    const { container } = render(<Rail enabled />);
    const trigger = screen.getByRole("button", { name: "Projects" });
    fireEvent.pointerOver(trigger);
    const tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("Projects");
    expect(container.contains(tip)).toBe(false);
    fireEvent.pointerLeave(trigger.parentElement as HTMLElement);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    fireEvent.focus(trigger);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
  });

  it("stays off when the sidebar is expanded", () => {
    render(<Rail enabled={false} />);
    fireEvent.pointerOver(screen.getByRole("button", { name: "Projects" }));
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });
});
