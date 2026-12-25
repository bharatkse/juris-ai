// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { takeFirstMessage } from "@/features/chat/first-message";

const replace = vi.fn();
const mutateAsync = vi.fn(async (title?: string) => ({ id: "conv_1", title }));

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/features/usage/queries", () => ({
  useComposerUsage: () => ({ locked: null, warning: null }),
}));
vi.mock("@/features/models/components/composer-model-picker", () => ({
  ComposerModelPicker: () => null,
}));
vi.mock("@/features/conversations/queries", () => ({
  useCreateConversation: () => ({ mutateAsync, isPending: false }),
}));

const { EmptyWorkspace } = await import(
  "@/features/conversations/components/empty-workspace"
);

afterEach(() => {
  cleanup();
  replace.mockClear();
  mutateAsync.mockClear();
});

describe("EmptyWorkspace", () => {
  it("sends a typed question on the new conversation, not as a pre-filled draft", async () => {
    const user = userEvent.setup();
    render(<EmptyWorkspace />);

    await user.type(screen.getByLabelText("Legal question"), "Explain Article 21");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(mutateAsync).toHaveBeenCalledWith("Explain Article 21");
    expect(replace).toHaveBeenCalledWith("/app/c/conv_1");
    expect(takeFirstMessage("conv_1")).toEqual({
      message: "Explain Article 21",
      files: [],
    });
  });

  it("pre-fills a starter prompt without sending it", async () => {
    const user = userEvent.setup();
    render(<EmptyWorkspace />);

    await user.click(screen.getByRole("button", { name: "Legal research" }));

    expect(replace).toHaveBeenCalledWith(expect.stringMatching(/^\/app\/c\/conv_1\?prompt=/u));
    expect(takeFirstMessage("conv_1")).toBeUndefined();
  });
});
