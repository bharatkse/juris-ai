// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Logo } from "@/components/brand/logo";
import { LogoMark } from "@/components/brand/logo-mark";

afterEach(cleanup);

describe("LogoMark", () => {
  it("picks the compact variant at 32px and below", () => {
    const { container, rerender } = render(<LogoMark size={32} />);
    expect(container.querySelector("svg")).toHaveAttribute(
      "data-variant",
      "compact",
    );
    rerender(<LogoMark size={48} />);
    expect(container.querySelector("svg")).toHaveAttribute(
      "data-variant",
      "full",
    );
    rerender(<LogoMark size={24} variant="full" />);
    expect(container.querySelector("svg")).toHaveAttribute(
      "data-variant",
      "full",
    );
  });

  it("is labelled by default and hidden when decorative", () => {
    const { container, rerender } = render(<LogoMark />);
    expect(screen.getByRole("img", { name: "Juris-AI" })).toBeInTheDocument();
    rerender(<LogoMark decorative />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(container.querySelector("svg")).toHaveAttribute(
      "aria-hidden",
      "true",
    );
  });

  it("colors the mark from the theme variables, not fixed values", () => {
    const { container } = render(<LogoMark size={64} />);
    expect(container.querySelector("rect")).toHaveClass("fill-brand-tile");
    expect(container.innerHTML).not.toMatch(/#[0-9a-f]{3,6}/iu);
  });
});

describe("Logo", () => {
  it("renders one labelled image with a decorative mark", () => {
    const { container } = render(<Logo size="md" />);
    expect(screen.getAllByRole("img")).toHaveLength(1);
    expect(screen.getByRole("img", { name: "Juris-AI" })).toBeInTheDocument();
    expect(container.querySelector("svg")).toHaveAttribute("width", "32");
    expect(container.querySelector("[data-brand-wordmark]")).toHaveTextContent(
      "Juris·AI",
    );
  });

  it("can drop the mark", () => {
    const { container } = render(<Logo showMark={false} />);
    expect(container.querySelector("svg")).toBeNull();
  });
});
