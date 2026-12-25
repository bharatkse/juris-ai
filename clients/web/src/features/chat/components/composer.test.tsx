// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ComposerUsage } from "@/features/usage/meters";

const QUIET: ComposerUsage = { locked: null, warning: null };
let composerUsage: ComposerUsage = QUIET;
vi.mock("@/features/usage/queries", () => ({
  useComposerUsage: () => composerUsage,
}));

// The model picker has its own tests (e2e); it needs the server's settings.
vi.mock("@/features/models/components/composer-model-picker", () => ({
  ComposerModelPicker: () => null,
}));

const { Composer } = await import("@/features/chat/components/composer");

afterEach(() => {
  cleanup();
  composerUsage = QUIET;
});

describe("Composer cancellation behavior", () => {
  it("preserves text and files when a stopped send returns false", async () => {
    const onSend = vi.fn().mockResolvedValue(false);
    const user = userEvent.setup();
    const { container } = render(<Composer sending={false} onSend={onSend} />);
    const question = screen.getByLabelText("Legal question");
    const file = new File(["context"], "context.txt", {
      type: "text/plain",
    });

    await user.type(question, "Preserve this draft");
    await user.upload(
      container.querySelector('input[type="file"]') as HTMLInputElement,
      file,
    );
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(onSend).toHaveBeenCalledWith({
      message: "Preserve this draft",
      files: [file],
    });
    expect(question).toHaveValue("Preserve this draft");
    expect(screen.getByText("context.txt")).toBeInTheDocument();
  });

  it("replaces Send with Stop while generating", async () => {
    const onStop = vi.fn();
    render(<Composer sending onSend={vi.fn()} onStop={onStop} />);
    expect(
      screen.queryByRole("button", { name: "Send" }),
    ).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  it("keeps the input editable while generating but does not send", async () => {
    const onSend = vi.fn();
    const user = userEvent.setup();
    render(<Composer sending onSend={onSend} onStop={vi.fn()} />);
    const question = screen.getByLabelText("Legal question");
    expect(question).toBeEnabled();
    await user.type(question, "Next question{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(question).toHaveValue("Next question");
  });

  it("keeps a draft typed during the turn when the sent text is cleared", async () => {
    let finish: (value: boolean) => void = () => {};
    const onSend = vi.fn(
      () => new Promise<boolean>((resolve) => (finish = resolve)),
    );
    const user = userEvent.setup();
    const { rerender } = render(<Composer sending={false} onSend={onSend} />);
    const question = screen.getByLabelText("Legal question");
    await user.type(question, "First{Enter}");
    rerender(<Composer sending onSend={onSend} onStop={vi.fn()} />);
    await user.clear(question);
    await user.type(question, "Second draft");
    finish(true);
    rerender(<Composer sending={false} onSend={onSend} resetVersion={1} />);
    expect(await screen.findByDisplayValue("Second draft")).toBeInTheDocument();
  });
});

describe("Composer usage limits", () => {
  const status = {
    used: 1000,
    limit: 1000,
    resetsAt: new Date(Date.now() + 3_600_000).toISOString(),
  };

  it("locks sending while a usage window is used up", async () => {
    composerUsage = { locked: { window: "daily", ...status }, warning: null };
    const onSend = vi.fn();
    const user = userEvent.setup();
    render(<Composer sending={false} onSend={onSend} />);

    expect(screen.getByText("Daily usage limit reached")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View usage" })).toHaveAttribute(
      "href",
      "/settings/usage",
    );
    const question = screen.getByLabelText("Legal question");
    await user.type(question, "Still typing{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(question).toHaveValue("Still typing");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("warns from 80% without locking", async () => {
    composerUsage = {
      locked: null,
      warning: { window: "weekly", ...status, used: 850 },
    };
    const onSend = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<Composer sending={false} onSend={onSend} />);

    expect(
      screen.getByText(/You've used 85% of your weekly allowance\. It resets/u),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText("Legal question"), "Ask{Enter}");
    expect(onSend).toHaveBeenCalledOnce();
  });
});
