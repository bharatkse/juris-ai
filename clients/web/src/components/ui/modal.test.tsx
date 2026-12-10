// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { Modal } from "@/components/ui/modal";

beforeAll(() => {
  // jsdom has <dialog> but not showModal()/close().
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function close() {
    this.removeAttribute("open");
    this.dispatchEvent(new Event("close"));
  };
});

afterEach(cleanup);

describe("Modal", () => {
  it("is a dialog labelled by its title, capped to the viewport, a sheet on mobile", () => {
    render(
      <Modal open onOpenChange={vi.fn()} title="New project">
        <p>Body</p>
      </Modal>,
    );
    const dialog = screen.getByRole("dialog", { name: "New project" });
    expect(dialog).toHaveAttribute("open");
    expect(dialog.className).toContain("max-h-[calc(100dvh-2rem)]");
    expect(dialog.className).toContain("overflow-y-auto");
    expect(dialog.className).toContain("max-sm:h-dvh");
  });

  it("closes on Esc (cancel) unless an action is running", () => {
    const onOpenChange = vi.fn();
    const { rerender } = render(
      <Modal open onOpenChange={onOpenChange} title="Rename" dismissible={false}>
        <p>Body</p>
      </Modal>,
    );
    const dialog = screen.getByRole("dialog", { name: "Rename" });
    fireEvent(dialog, new Event("cancel", { cancelable: true }));
    expect(onOpenChange).not.toHaveBeenCalled();

    rerender(
      <Modal open onOpenChange={onOpenChange} title="Rename">
        <p>Body</p>
      </Modal>,
    );
    fireEvent(dialog, new Event("cancel", { cancelable: true }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("keeps a visually hidden title for labelling (search palette)", () => {
    render(
      <Modal open onOpenChange={vi.fn()} title="Search" titleHidden>
        <input aria-label="Search workspace" />
      </Modal>,
    );
    expect(screen.getByRole("dialog", { name: "Search" })).toBeInTheDocument();
    expect(screen.getByText("Search")).toHaveClass("sr-only");
  });
});
