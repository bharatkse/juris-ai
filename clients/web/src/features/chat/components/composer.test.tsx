// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Composer } from "@/features/chat/components/composer";

afterEach(cleanup);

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
