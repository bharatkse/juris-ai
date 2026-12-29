// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { HelpPage } from "@/features/settings/components/placeholder-pages";

afterEach(cleanup);

describe("HelpPage", () => {
  it("shows shortcuts but no Documentation row until help content exists", () => {
    const { container } = render(<HelpPage />);

    expect(screen.getByRole("heading", { name: "Help" })).toBeInTheDocument();
    expect(screen.getByText("Keyboard shortcuts")).toBeInTheDocument();
    expect(screen.queryByText("Documentation")).not.toBeInTheDocument();
    expect(container.textContent).not.toMatch(/README|\.md\b/u);
  });
});
