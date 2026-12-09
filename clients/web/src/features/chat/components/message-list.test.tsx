// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { MessageList } from "@/features/chat/components/message-list";
import type { ChatStreamProgress } from "@/features/chat/stream";

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(cleanup);

describe("MessageList streaming state", () => {
  it("marks progressive content as a draft without a Stop control", () => {
    render(
      <MessageList
        messages={[]}
        pending={{ content: "Question", files: [] }}
        streamProgress={{
          status: "working",
          phase: "answering",
          draftContent: "Uncommitted draft content",
        }}
        answerDetails={{}}
        approvalStates={{}}
        userFiles={{}}
        onOpenCitations={vi.fn()}
        onApprovalDecision={vi.fn()}
      />,
    );

    expect(screen.getByText("Working on the answer…")).toBeInTheDocument();
    expect(screen.getByText("Drafting · not final")).toBeInTheDocument();
    expect(
      screen.getByRole("article", { name: "Juris AI draft response" }),
    ).toHaveAttribute("aria-busy", "true");
    expect(screen.getByText("Uncommitted draft content")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Stop" }),
    ).not.toBeInTheDocument();
  });

  function renderWith(progress: ChatStreamProgress) {
    return (
      <MessageList
        messages={[]}
        pending={{ content: "Question", files: [] }}
        streamProgress={progress}
        answerDetails={{}}
        approvalStates={{}}
        userFiles={{}}
        onOpenCitations={vi.fn()}
        onApprovalDecision={vi.fn()}
      />
    );
  }

  it("labels a provisional draft as not yet checked", () => {
    render(
      renderWith({
        status: "provisional",
        draftContent: "Article 21 protects life and personal liberty.",
        provisional: true,
      }),
    );

    expect(
      screen.getByText("Draft · checking before it's final"),
    ).toBeInTheDocument();
    expect(screen.getByText("Checking the answer…")).toBeInTheDocument();
    expect(
      screen.getByRole("article", { name: "Juris AI draft response" }),
    ).toHaveAttribute("data-draft-state", "provisional");
  });

  it("applies a correction in place, without duplicating or clearing the draft", () => {
    const { rerender } = render(
      renderWith({
        status: "provisional",
        draftContent: "First draft text.",
        provisional: true,
      }),
    );
    const article = screen.getByRole("article", {
      name: "Juris AI draft response",
    });

    rerender(
      renderWith({
        status: "corrected",
        draftContent: "Verified replacement text.",
        provisional: false,
        correction: "answer_replaced",
      }),
    );

    // Same element, new text, old text gone, one notice.
    expect(
      screen.getByRole("article", { name: "Juris AI draft response" }),
    ).toBe(article);
    expect(article).toHaveAttribute("data-draft-state", "corrected");
    expect(screen.getByText("Verified replacement text.")).toBeInTheDocument();
    expect(screen.queryByText("First draft text.")).not.toBeInTheDocument();
    expect(
      screen.getByText("Updated after checking the answer against the sources"),
    ).toBeInTheDocument();
  });
});
