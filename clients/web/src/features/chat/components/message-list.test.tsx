// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { MessageList } from "@/features/chat/components/message-list";
import { LEGACY_NOT_FOUND_LABEL } from "@/features/chat/answer-basis";
import { capabilitiesKeys } from "@/features/capabilities/queries";
import type { ChatStreamProgress } from "@/features/chat/stream";
import type { Message } from "@/types/api";

vi.mock("@/features/auth/use-current-user", () => ({
  useCurrentUser: () => ({ data: { id: "user_feedback" } }),
}));

const scrollTo = vi.fn();

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  // jsdom has no Element.scrollTo; the list scrolls itself with it.
  Element.prototype.scrollTo = scrollTo as unknown as Element["scrollTo"];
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

describe("MessageList scrolling", () => {
  function list(draftContent: string) {
    return (
      <MessageList
        messages={[]}
        pending={{ content: "Question", files: [] }}
        streamProgress={{ status: "working", phase: "answering", draftContent }}
        answerDetails={{}}
        approvalStates={{}}
        userFiles={{}}
        onOpenCitations={vi.fn()}
        onApprovalDecision={vi.fn()}
      />
    );
  }

  it("follows the streaming draft by scrolling the list itself, not its ancestors", () => {
    scrollTo.mockClear();
    const scrollIntoView = vi.mocked(Element.prototype.scrollIntoView);
    scrollIntoView.mockClear();
    const { rerender } = render(list("First"));
    const log = screen.getByRole("log", { name: "Conversation messages" });
    expect(scrollTo.mock.contexts.at(-1)).toBe(log);
    const calls = scrollTo.mock.calls.length;
    rerender(list("First words, then more"));
    expect(scrollTo.mock.calls.length).toBe(calls + 1);
    expect(scrollTo.mock.calls.at(-1)?.[0]).toMatchObject({ behavior: "auto" });
    expect(scrollIntoView).not.toHaveBeenCalled();
  });

  it("stays put while the reader has scrolled up", () => {
    const { rerender } = render(list("First"));
    const log = screen.getByRole("log", { name: "Conversation messages" });
    Object.defineProperties(log, {
      scrollHeight: { configurable: true, value: 2000 },
      clientHeight: { configurable: true, value: 500 },
      scrollTop: { configurable: true, writable: true, value: 200 },
    });
    fireEvent.scroll(log);
    scrollTo.mockClear();
    rerender(list("First words, then more"));
    expect(scrollTo).not.toHaveBeenCalled();
    // "Scroll to bottom" brings it back and follows again.
    fireEvent.click(screen.getByRole("button", { name: "Scroll to bottom" }));
    expect(scrollTo).toHaveBeenLastCalledWith({
      top: 2000,
      behavior: "smooth",
    });
    rerender(list("First words, then more and more"));
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 2000, behavior: "auto" });
  });
});

describe("MessageList failed and cancelled turns", () => {
  function row(
    id: string,
    role: Message["role"],
    status: Message["status"],
    extra: Partial<Message> = {},
  ): Message {
    return {
      id,
      conversation_id: "c",
      parent_message_id: null,
      role,
      status,
      content: role === "user" ? `Question ${id}` : "",
      metadata: {},
      created_at: "2026-09-15T10:00:00Z",
      ...extra,
    };
  }

  function list(messages: Message[], props: Record<string, unknown> = {}) {
    // Assistant rows read GET /capabilities; leave it pending (RAG UI shown).
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, enabled: false } },
    });
    return (
      <QueryClientProvider client={client}>
        <MessageList
          messages={messages}
          answerDetails={{}}
          approvalStates={{}}
          userFiles={{}}
          onOpenCitations={vi.fn()}
          onApprovalDecision={vi.fn()}
          {...props}
        />
      </QueryClientProvider>
    );
  }

  it("shows a cancelled turn as stopped and only the latest failure as retryable", async () => {
    const onRetryTurn = vi.fn();
    render(
      list(
        [
          row("u1", "user", "complete"),
          row("a1", "assistant", "cancelled", { parent_message_id: "u1" }),
          row("u2", "user", "complete"),
          row("a2", "assistant", "failed", {
            parent_message_id: "u2",
            error_code: "EXECUTION_TIMEOUT",
          }),
        ],
        { onRetryTurn },
      ),
    );

    expect(screen.getByText("Stopped.")).toBeInTheDocument();
    expect(screen.getByText("This answer failed")).toBeInTheDocument();
    expect(
      screen.getByText("The answer took too long and was stopped."),
    ).toBeInTheDocument();
    const retries = screen.getAllByRole("button", { name: "Retry" });
    expect(retries).toHaveLength(1);
    await userEvent.setup().click(retries[0]);
    expect(onRetryTurn).toHaveBeenCalledWith(
      expect.objectContaining({ id: "u2" }),
      [],
    );
  });

  it("disables retry while a message is sending", () => {
    render(
      list([row("u1", "user", "complete"), row("a1", "assistant", "failed")], {
        onRetryTurn: vi.fn(),
        retryDisabled: true,
      }),
    );
    expect(screen.getByRole("button", { name: "Retry" })).toBeDisabled();
  });
});

describe("MessageList approval after a reload", () => {
  it.each([
    ["unknown", /check whether it arrived/i, false],
    ["not_sent", /not sent\. retry to send it/i, true],
    ["sent", /^sent\.$/i, false],
  ] as const)(
    "shows %s from the stored message, not a request to approve again",
    (sendOutcome, text, retry) => {
      const message: Message = {
        id: "a1",
        conversation_id: "c",
        parent_message_id: null,
        role: "assistant",
        status: "complete",
        content: "This needs your approval before I can continue.",
        metadata: {
          approval: {
            approval_id: "appr_1",
            status: "approved",
            send_outcome: sendOutcome,
            can_retry: retry,
            expires_at: "2026-09-15T10:15:00Z",
          },
        },
        created_at: "2026-09-15T10:00:00Z",
      };
      render(
        <QueryClientProvider client={new QueryClient()}>
          <MessageList
            messages={[message]}
            answerDetails={{}}
            approvalStates={{}}
            userFiles={{}}
            onOpenCitations={vi.fn()}
            onApprovalDecision={vi.fn()}
            onApprovalResume={vi.fn()}
          />
        </QueryClientProvider>,
      );

      expect(screen.getByText(text)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
      expect(screen.queryAllByRole("button", { name: "Retry" })).toHaveLength(
        retry ? 1 : 0,
      );
    },
  );
});

describe("MessageList general-information badge", () => {
  const BODY = "Article 21 protects life and personal liberty.";

  function answer(extra: Partial<Message> = {}): Message {
    return {
      id: "a1",
      conversation_id: "c",
      parent_message_id: null,
      role: "assistant",
      status: "complete",
      content: BODY,
      metadata: {},
      created_at: "2026-09-15T10:00:00Z",
      ...extra,
    };
  }

  function list(messages: Message[], rag?: "enabled" | "disabled") {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, enabled: false } },
    });
    if (rag) client.setQueryData(capabilitiesKeys.all, { rag });
    return (
      <QueryClientProvider client={client}>
        <MessageList
          messages={messages}
          answerDetails={{}}
          approvalStates={{}}
          userFiles={{}}
          onOpenCitations={vi.fn()}
          onApprovalDecision={vi.fn()}
        />
      </QueryClientProvider>
    );
  }

  it("shows the badge above a general_knowledge answer with a keyboard-reachable tip", async () => {
    render(list([answer({ answer_basis: "general_knowledge" })]));

    const article = screen.getByRole("article", { name: "Juris AI response" });
    const badge = screen.getByText("General information");
    expect(article.firstElementChild).toContainElement(badge);
    const tip = screen.getByRole("button", {
      name: "About general information",
    });
    expect(tip).toHaveAccessibleDescription(
      "No matching passage was found in the library. This answer draws on general legal knowledge and has no citations. Verify it before relying on it.",
    );
    // The scrollable message log is the first tab stop, the tip the next.
    const user = userEvent.setup();
    await user.tab();
    await user.tab();
    expect(tip).toHaveFocus();
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "No matching passage was found in the library.",
      { normalizeWhitespace: true },
    );
  });

  it("shows the lawyer-review notice with a drafted document, and only then", () => {
    render(
      list([
        answer({
          metadata: { intent: "drafting", answer_basis: "general_knowledge" },
        }),
      ]),
    );
    const article = screen.getByRole("article", { name: "Juris AI response" });
    const notice = screen.getByText("Review with a lawyer before use");
    expect(article.firstElementChild).toContainElement(notice);
    expect(screen.getByText("General information")).toBeInTheDocument();
  });

  it("shows no lawyer-review notice for an ordinary answer", () => {
    render(list([answer({ answer_basis: "general_knowledge" })]));
    expect(screen.queryByText("Review with a lawyer before use")).toBeNull();
  });

  it("uses the document-search-off tip when RAG is off", () => {
    render(list([answer({ answer_basis: "general_knowledge" })], "disabled"));
    expect(
      screen.getByRole("button", { name: "About general information" }),
    ).toHaveAccessibleDescription(
      "Document search isn't enabled, so this answer draws on general legal knowledge and has no citations. Verify it before relying on it.",
    );
  });

  it("marks an answer the turn's time ran out on as incomplete", () => {
    render(
      list([
        answer({
          metadata: { termination_reason: "partial_timeout", answered: false },
        }),
      ]),
    );
    const notice = screen.getByRole("status");
    expect(notice).toHaveTextContent("Incomplete answer");
    expect(notice).toHaveTextContent("isn't a full answer");
  });

  it("shows no badge on a library answer", () => {
    render(list([answer({ answer_basis: "library" })], "enabled"));
    expect(screen.queryByText("General information")).not.toBeInTheDocument();
  });

  it("strips the legacy sentence from a stored answer and badges it", () => {
    render(list([answer({ content: `${LEGACY_NOT_FOUND_LABEL}\n\n${BODY}` })]));
    expect(screen.getByText("General information")).toBeInTheDocument();
    expect(screen.getByText(BODY)).toBeInTheDocument();
    expect(
      screen.queryByText(LEGACY_NOT_FOUND_LABEL, { exact: false }),
    ).not.toBeInTheDocument();
  });

  it("copies the answer without the badge or the legacy sentence", async () => {
    const user = userEvent.setup();
    const writeText = vi
      .spyOn(navigator.clipboard, "writeText")
      .mockResolvedValue(undefined);
    render(
      list([
        answer({
          content: `${LEGACY_NOT_FOUND_LABEL}\n\n${BODY}`,
          answer_basis: "general_knowledge",
        }),
      ]),
    );
    await user.click(screen.getByRole("button", { name: "Copy message" }));
    expect(writeText).toHaveBeenCalledWith(BODY);
  });
});

describe("MessageList answer actions", () => {
  function row(
    id: string,
    role: Message["role"],
    extra: Partial<Message> = {},
  ): Message {
    return {
      id,
      conversation_id: "c1",
      role,
      status: "complete",
      content: role === "user" ? `Question ${id}` : `Answer ${id}`,
      metadata: {},
      created_at: "2026-09-15T10:00:00Z",
      ...extra,
    } as Message;
  }

  function list(messages: Message[], onRetryTurn = vi.fn()) {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, enabled: false } },
    });
    return (
      <QueryClientProvider client={client}>
        <MessageList
          messages={messages}
          answerDetails={{}}
          approvalStates={{}}
          userFiles={{}}
          onOpenCitations={vi.fn()}
          onApprovalDecision={vi.fn()}
          onRetryTurn={onRetryTurn}
        />
      </QueryClientProvider>
    );
  }

  it("asks the newest finished question again from its Retry action only", async () => {
    const user = userEvent.setup();
    const onRetryTurn = vi.fn();
    render(
      list(
        [
          row("u1", "user"),
          row("a1", "assistant"),
          row("u2", "user"),
          row("a2", "assistant"),
        ],
        onRetryTurn,
      ),
    );
    const groups = screen.getAllByRole("group", { name: "Answer actions" });
    expect(groups).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetryTurn).toHaveBeenCalledWith(
      expect.objectContaining({ id: "u2" }),
      [],
    );
  });

  it("marks an answer good or bad, keeps it on this device, and clears it on a second click", async () => {
    const user = userEvent.setup();
    localStorage.clear();
    render(list([row("u1", "user"), row("a1", "assistant")]));
    const good = screen.getByRole("button", { name: "Good response" });
    await user.click(good);
    expect(good).toHaveAttribute("aria-pressed", "true");
    expect(
      localStorage.getItem("juris:user_feedback:answer-feedback"),
    ).toContain('"a1":"good"');
    await user.click(screen.getByRole("button", { name: "Bad response" }));
    expect(good).toHaveAttribute("aria-pressed", "false");
    await user.click(screen.getByRole("button", { name: "Bad response" }));
    expect(
      localStorage.getItem("juris:user_feedback:answer-feedback"),
    ).not.toContain("a1");
  });
});
