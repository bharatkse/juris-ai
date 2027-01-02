// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  render as renderPlain,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApprovalCard } from "@/features/approvals/components/approval-card";
import type { ApprovalDraft, ApprovalMetadata } from "@/types/api";

const DRAFT: ApprovalDraft = {
  approval_id: "approval_1",
  tool_name: "email_send",
  route: { server: "sandbox-messaging", sandbox: true },
  fields: {
    to: "client@example.org",
    subject: "Case 84021",
    body: "Please sign.\nThank you.",
  },
  invalid_fields: [],
  fingerprint: "f".repeat(64),
};

/** What loading the message answers, one call after another; the last stays. */
let answers: Array<() => Promise<Response> | Response>;
let loads: string[];

const shows = (draft: Partial<ApprovalDraft> = {}) => () =>
  Response.json({ success: true, data: { ...DRAFT, ...draft } });
const fails = (status: number, code: string) => () =>
  Response.json(
    { success: false, error: { code, message: "no" } },
    { status },
  );

beforeEach(() => {
  answers = [shows()];
  loads = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      loads.push(String(input));
      return (answers.length > 1 ? answers.shift()! : answers[0]!)();
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function render(card: ReactNode) {
  const client = new QueryClient();
  return {
    client,
    ...renderPlain(card, {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }),
  };
}

describe("ApprovalCard", () => {
  const button = (name: string) => screen.getByRole("button", { name });
  const field = (name: string) =>
    document.querySelector(`[data-field="${name}"]`);

  function waiting(error?: string) {
    const onDecision = vi.fn().mockResolvedValue(undefined);
    return {
      onDecision,
      ...render(
        <ApprovalCard
          approval={{
            approval_id: "approval_1",
            status: "waiting",
            expires_at: "2099-01-01T00:00:00Z",
          }}
          error={error}
          onDecision={onDecision}
        />,
      ),
    };
  }

  it("shows the whole message and approves what it showed", async () => {
    const { onDecision } = waiting();
    await waitFor(() => expect(button("Approve")).toBeEnabled());

    expect(loads).toEqual(["/api/backend/approvals/approval_1/draft"]);
    expect(field("to")).toHaveTextContent("client@example.org");
    expect(field("subject")).toHaveTextContent("Case 84021");
    expect(field("body")?.textContent).toBe("Please sign.\nThank you.");
    expect(field("cc")).toBeNull();
    expect(
      screen.getByText("Goes out through: Test server (sandbox)"),
    ).toBeInTheDocument();

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Decision reason (optional)"), "Reviewed");
    await user.click(button("Approve"));
    expect(onDecision).toHaveBeenCalledWith("approve", {
      reason: "Reviewed",
      draftFingerprint: DRAFT.fingerprint,
    });
  });

  it("shows cc, bcc and a field it doesn't know", async () => {
    answers = [
      shows({
        fields: {
          reply_to: { name: "x" },
          ...DRAFT.fields,
          cc: ["a@example.org", "b@example.org"],
          bcc: ["c@example.org"],
        },
      }),
    ];
    waiting();
    await waitFor(() => expect(field("cc")).not.toBeNull());

    expect(field("cc")).toHaveTextContent("a@example.org, b@example.org");
    expect(field("bcc")).toHaveTextContent("c@example.org");
    expect(field("reply_to")).toHaveTextContent('{ "name": "x" }');
  });

  it("shows a Slack post", async () => {
    answers = [
      shows({
        tool_name: "slack_post",
        fields: { channel: "#case-84021", text: "Reminder" },
      }),
    ];
    waiting();
    await waitFor(() => expect(field("channel")).not.toBeNull());
    expect(field("channel")).toHaveTextContent("#case-84021");
    expect(field("text")).toHaveTextContent("Reminder");
  });

  it("folds a long message and says how much is hidden", async () => {
    const body = Array.from({ length: 40 }, (_, i) => `Line ${i + 1}`).join("\n");
    answers = [shows({ fields: { ...DRAFT.fields, body } })];
    waiting();

    const more = await screen.findByRole("button", {
      name: "28 more lines. Show all",
    });
    expect(field("body")).not.toHaveTextContent("Line 13");
    await userEvent.setup().click(more);
    expect(field("body")?.textContent).toBe(body);
  });

  it("can't be approved or edited until the message is there", async () => {
    let arrive: (response: Response) => void = () => {};
    answers = [() => new Promise<Response>((done) => (arrive = done))];
    waiting();

    expect(screen.getByText("Loading the message…")).toBeInTheDocument();
    expect(button("Approve")).toBeDisabled();
    expect(button("Edit")).toBeDisabled();
    expect(button("Reject")).toBeEnabled();

    await act(async () => arrive(shows()()));
    await waitFor(() => expect(button("Approve")).toBeEnabled());
  });

  it("offers only Reject and another try when loading failed", async () => {
    answers = [fails(500, "INTERNAL_SERVER_ERROR"), shows()];
    const { onDecision } = waiting();
    const again = await screen.findByRole("button", { name: "Load again" });

    expect(screen.getByRole("alert")).toHaveTextContent(
      "The message couldn't be loaded, so it can't be approved yet.",
    );
    expect(button("Approve")).toBeDisabled();
    expect(button("Edit")).toBeDisabled();
    const user = userEvent.setup();
    await user.click(button("Reject"));
    expect(onDecision).toHaveBeenCalledWith("reject", { reason: undefined });

    await user.click(again);
    await waitFor(() => expect(button("Approve")).toBeEnabled());
  });

  it("can't be approved while sending isn't set up", async () => {
    answers = [shows({ route: null })];
    waiting();
    expect(
      await screen.findByText("Sending isn't set up, so this can't be approved."),
    ).toBeInTheDocument();
    expect(button("Approve")).toBeDisabled();
    expect(button("Edit")).toBeDisabled();
  });

  it("names the server of a direct route", async () => {
    answers = [shows({ route: { server: "gmail", sandbox: false } })];
    waiting();
    expect(await screen.findByText("Goes out through: gmail")).toBeInTheDocument();
  });

  it("can't approve a message that breaks the tool's rules", async () => {
    answers = [shows({ invalid_fields: ["to"] })];
    waiting();
    expect(
      await screen.findByText("This can't be sent as it is. Check: To."),
    ).toBeInTheDocument();
    expect(button("Approve")).toBeDisabled();
  });

  it("shows markup and links as plain text", async () => {
    const body = '<img src="x"> [Pay here](https://evil.example) **bold**';
    answers = [shows({ fields: { ...DRAFT.fields, body } })];
    const { container } = waiting();
    await waitFor(() => expect(field("body")?.textContent).toBe(body));
    expect(container.querySelector("img, a, strong")).toBeNull();
  });

  it("marks hidden characters and warns about look-alike addresses", async () => {
    answers = [
      shows({
        fields: {
          to: "cli\u0435nt@example.org",
          subject: "Safe\u202Egnp",
          body: "Pay\u200B now",
          cc: ["a@xn--exmple-4nf.org"],
        },
      }),
    ];
    waiting();
    await waitFor(() => expect(field("subject")).not.toBeNull());

    expect(field("subject")).toHaveTextContent("Safe[U+202E]gnp");
    expect(field("body")).toHaveTextContent("Pay[U+200B] now");
    const notes = screen.getAllByRole("note").map((note) => note.textContent);
    expect(notes).toEqual([
      expect.stringContaining("different alphabets"),
      expect.stringContaining("xn--"),
      expect.stringContaining("characters that don't show"),
      expect.stringContaining("characters that don't show"),
    ]);
  });

  it("edits the fields and sends only what changed", async () => {
    answers = [
      shows({ fields: { ...DRAFT.fields, cc: ["a@example.org"] } }),
    ];
    const { onDecision } = waiting();
    await waitFor(() => expect(button("Edit")).toBeEnabled());
    const user = userEvent.setup();
    await user.click(button("Edit"));
    expect(button("Approve with changes")).toBeDisabled();

    await user.type(screen.getByLabelText("Subject"), ", reminder");
    await user.type(screen.getByLabelText("Cc"), ", b@example.org");
    await user.click(button("Approve with changes"));
    expect(onDecision).toHaveBeenCalledWith("edit", {
      reason: undefined,
      draftFingerprint: DRAFT.fingerprint,
      editedPayload: {
        subject: "Case 84021, reminder",
        cc: ["a@example.org", "b@example.org"],
      },
    });

    await user.click(button("Discard changes"));
    expect(field("subject")?.textContent).toBe("Case 84021");
  });

  it("drops the message with the card", async () => {
    const { client, unmount } = waiting();
    await waitFor(() => expect(button("Approve")).toBeEnabled());
    unmount();
    await waitFor(() => expect(client.getQueryCache().getAll()).toEqual([]));
  });

  it("shows the message a retry would send", async () => {
    decided({ ...notSent });
    await waitFor(() => expect(field("body")).not.toBeNull());
  });

  function decided(state: Partial<ApprovalMetadata>) {
    const onResume = vi.fn().mockResolvedValue(undefined);
    render(
      <ApprovalCard
        approval={{
          approval_id: "approval_3",
          status: "approved",
          expires_at: "2026-09-15T10:00:00Z",
          ...state,
        }}
        onDecision={vi.fn()}
        onResume={onResume}
      />,
    );
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    return onResume;
  }

  const failed = { resume_status: "failed" } as const;
  const completed = { resume_status: "completed" } as const;

  it.each<[string, Partial<ApprovalMetadata>, string]>([
    [
      "sent, conversation broke",
      { ...failed, send_outcome: "sent", can_retry: true },
      "Sent. The conversation couldn't continue. Retry to finish it; it won't be sent again.",
    ],
    [
      "not sent",
      { ...failed, send_outcome: "not_sent", can_retry: true },
      "Not sent. Retry to send it.",
    ],
    [
      "refused, conversation broke",
      { ...failed, send_outcome: "refused", can_retry: true },
      "Not sent: the request was refused.",
    ],
    [
      "rejected, conversation broke",
      { ...failed, status: "rejected", can_retry: true },
      "The conversation couldn't continue after your decision. Retry to finish it.",
    ],
  ])("%s: says so and offers a retry", async (_name, state, text) => {
    const onResume = decided(state);

    expect(screen.getByRole("status")).toHaveTextContent(text);
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(onResume).toHaveBeenCalledExactlyOnceWith({ kind: "retry" });
  });

  const notSent = {
    ...failed,
    send_outcome: "not_sent",
    can_retry: true,
  } as const;

  it.each<[NonNullable<ApprovalMetadata["not_sent_reason"]>, string]>([
    ["send_count_unavailable", "Not sent: the checks before sending couldn't be completed. Retry in a moment."],
    ["approval_unavailable", "Not sent: the checks before sending couldn't be completed. Retry in a moment."],
    ["sends_blocked", "Not sent: an administrator has paused sending. Retry once it's allowed again."],
    ["approval_missing", "Not sent: your approval couldn't be confirmed. Retry to send it."],
    ["approval_mismatch", "Not sent: your approval couldn't be confirmed. Retry to send it."],
    ["approval_token_refused", "Not sent: your approval couldn't be confirmed. Retry to send it."],
    ["direct_send_refused", "Not sent: sending isn't set up correctly. Ask an administrator."],
  ])("not sent, %s: says why and offers a retry", (reason, text) => {
    decided({ ...notSent, not_sent_reason: reason });

    expect(screen.getByRole("status")).toHaveTextContent(text);
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("says no more than before for a reason it doesn't know", () => {
    decided({ ...notSent, not_sent_reason: "new_reason" as never });
    expect(screen.getByRole("status")).toHaveTextContent("Not sent. Retry to send it.");
  });

  it.each<[NonNullable<ApprovalMetadata["not_sent_reason"]>, string]>([
    ["user_hour_limit", "you've reached the limit on messages for now"],
    ["user_day_limit", "you've reached the limit on messages for now"],
    ["global_day_limit", "the limit on messages from all users is reached"],
  ])("%s: offers the retry once there is room again", (reason, text) => {
    vi.useFakeTimers({ now: new Date("2026-09-15T10:00:00Z") });
    try {
      decided({
        ...notSent,
        not_sent_reason: reason,
        retry_at: "2026-09-15T10:20:00Z",
      });
      expect(screen.getByRole("status")).toHaveTextContent(text);
      expect(screen.getByRole("status")).toHaveTextContent(/You can retry at /u);
      expect(screen.queryByRole("button")).toBeNull();

      act(() => void vi.advanceTimersByTime(20 * 60_000));
      expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
      expect(screen.getByRole("status")).toHaveTextContent("Not sent. Retry to send it.");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the error of a retry, until the card has nothing left to retry", () => {
    const card = (state: Partial<ApprovalMetadata>) => (
      <ApprovalCard
        approval={{
          approval_id: "approval_3",
          status: "approved",
          expires_at: "2026-09-15T10:00:00Z",
          ...state,
        }}
        error="That retry didn't work."
        onDecision={vi.fn()}
        onResume={vi.fn()}
      />
    );
    const { rerender } = render(card(notSent));
    expect(screen.getByRole("alert")).toHaveTextContent("That retry didn't work.");

    rerender(card({ ...completed, send_outcome: "sent", can_retry: false }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each<[string, Partial<ApprovalMetadata>, string]>([
    [
      "sending",
      { resume_status: "in_progress", send_outcome: "sending" },
      "Sending…",
    ],
    ["sent", { ...completed, send_outcome: "sent" }, "Sent."],
    [
      "sent, conversation still going on",
      { resume_status: "in_progress", send_outcome: "sent" },
      "Sent.",
    ],
    [
      "not sent, approved too long ago",
      { ...failed, send_outcome: "not_sent", can_retry: false },
      "Not sent. This approval has expired. Ask again to send it.",
    ],
    [
      "refused",
      { ...completed, send_outcome: "refused" },
      "Not sent: the request was refused.",
    ],
    [
      "unknown",
      { ...completed, send_outcome: "unknown" },
      "This may already have been sent, but nothing confirmed it. Check whether it arrived before you ask for it again.",
    ],
    [
      "unknown, conversation broke",
      { ...failed, send_outcome: "unknown" },
      "This may already have been sent, but nothing confirmed it.",
    ],
    [
      "rejected",
      { ...completed, status: "rejected" },
      "The external action was not authorized.",
    ],
    ["expired", { status: "waiting" }, "Send a new message to request this action again."],
    [
      "cancelled with its conversation",
      { status: "cancelled", send_outcome: "not_sent" },
      "Nothing was sent. The conversation was deleted first.",
    ],
  ])("%s: says so and offers no retry", (_name, state, text) => {
    decided(state);

    expect(screen.getByRole("status")).toHaveTextContent(text);
    expect(screen.queryByRole("button")).toBeNull();
  });

  describe("from the user's own Gmail", () => {
    const GMAIL = { server: "google-gmail", sandbox: false, needs_connection: true };
    const QUESTION = {
      outcome: "needs_confirmation",
      title: "Allow Juris AI to use send_message for this recipient?",
      text: "To: client@example.org\nSubject: Case 84021\nBody:\n<b>Please</b> sign.",
    };
    const asking = {
      resume_status: "not_resumed",
      send_outcome: "needs_confirmation",
      from_own_account: true,
    } as const;

    function serve(question: unknown, status = 200) {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (input: string) => {
          loads.push(input);
          return input.endsWith("/draft")
            ? shows({ route: GMAIL, sender: "asha@example.org" })()
            : Response.json(
                status === 200
                  ? { success: true, data: question }
                  : { success: false, error: { code: "CONNECTIONS_UNAVAILABLE", message: "no" } },
                { status },
              );
        }),
      );
    }

    it("shows the sender", async () => {
      answers = [shows({ route: GMAIL, sender: "asha@example.org" })];
      waiting();
      await waitFor(() => expect(button("Approve")).toBeEnabled());
      expect(field("sender")).toHaveTextContent("From: asha@example.org");
      expect(screen.getByText("Goes out through: your Gmail account")).toBeVisible();
    });

    it("can't be approved without a connection, and says where to connect", async () => {
      answers = [shows({ route: GMAIL })];
      waiting();
      expect(
        await screen.findByRole("link", { name: "Open Integrations" }),
      ).toHaveAttribute("href", "/settings/integrations");
      expect(button("Approve")).toBeDisabled();
      await userEvent.setup().click(button("Edit"));
      expect(button("Approve with changes")).toBeDisabled();
    });

    it("shows our message and Google's question as plain text", async () => {
      serve(QUESTION);
      decided(asking);
      await waitFor(() => expect(button("Allow once")).toBeEnabled());

      expect(screen.getAllByRole("status")[0]).toHaveTextContent(
        "One more step: confirm with Google. Nothing has been sent yet.",
      );
      expect(field("google-question")?.textContent).toBe(QUESTION.text);
      expect(document.querySelector("b")).toBeNull();
      expect(field("body")).not.toBeNull();
      expect(screen.queryByText(/always/iu)).toBeNull();
      expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    });

    it.each([
      ["Allow once", true],
      ["Don't allow", false],
    ])("%s is the user's own click", async (name, allow) => {
      serve(QUESTION);
      const onResume = decided(asking);
      await waitFor(() => expect(button("Allow once")).toBeEnabled());
      expect(onResume).not.toHaveBeenCalled();
      await userEvent.setup().click(button(name));
      expect(onResume).toHaveBeenCalledExactlyOnceWith({ kind: "answer", allow });
    });

    it("marks characters in the question that don't show", async () => {
      serve({ ...QUESTION, text: "To: a\u202Eb@example.org" });
      decided(asking);
      await waitFor(() =>
        expect(field("google-question")).toHaveTextContent("a[U+202E]b@example.org"),
      );
    });

    it("can't be allowed unseen, but refused", async () => {
      serve(null, 503);
      const onResume = decided(asking);
      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Gmail couldn't be reached. Try again in a moment.",
      );
      expect(button("Allow once")).toBeDisabled();
      await userEvent.setup().click(button("Don't allow"));
      expect(onResume).toHaveBeenCalledExactlyOnceWith({ kind: "answer", allow: false });
    });

    it("asks how it ended, once, when the question is gone", async () => {
      serve({ outcome: "not_sent" });
      const onResume = decided(asking);
      await waitFor(() =>
        expect(onResume).toHaveBeenCalledExactlyOnceWith({ kind: "retry" }),
      );
      expect(button("Allow once")).toBeDisabled();
    });

    it.each([
      ["connection_ended", "your Gmail connection has ended", 1],
      ["connection_changed", "the Gmail connection changed since you approved this", 0],
    ] as const)("%s: is reviewed again", async (reason, text, links) => {
      const onResume = decided({
        ...failed,
        send_outcome: "not_sent",
        can_renew: true,
        not_sent_reason: reason,
      });
      expect(screen.getByRole("status")).toHaveTextContent(text);
      expect(screen.queryAllByRole("link")).toHaveLength(links);
      expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
      await userEvent.setup().click(button("Review again"));
      expect(onResume).toHaveBeenCalledExactlyOnceWith({ kind: "renew" });
    });

    it("checks again how an unconfirmed send ended", async () => {
      const onResume = decided({ ...failed, send_outcome: "unknown", can_retry: true });
      expect(screen.getByRole("status")).toHaveTextContent("never sends it");
      await userEvent.setup().click(button("Check again"));
      expect(onResume).toHaveBeenCalledExactlyOnceWith({ kind: "retry" });
      expect(loads).toEqual([]);
    });

    it.each<[Partial<ApprovalMetadata>, string]>([
      [{ ...completed, send_outcome: "sent" }, "Accepted by Gmail. If it can't be delivered, Gmail tells you in your inbox."],
      [{ ...completed, send_outcome: "refused", not_sent_reason: "user_declined" }, "Not sent: you didn't allow it."],
      [{ ...failed, send_outcome: "not_sent", not_sent_reason: "confirmation_expired" }, "Google's question wasn't answered in time"],
      [{ ...notSent, not_sent_reason: "recipient_not_allowed" }, "isn't on the list of people"],
      [{ ...notSent, not_sent_reason: "recipient_is_sender" }, "this is your own address"],
      [{ ...notSent, not_sent_reason: "message_invalid" }, "such as a copy to others"],
      [{ ...notSent, not_sent_reason: "connection_unavailable" }, "Gmail couldn't be reached"],
      [{ ...notSent, not_sent_reason: "confirmation_mismatch" }, "something other than the message you approved"],
      [{ ...notSent, not_sent_reason: "confirmation_repeated" }, "Google asked again after you allowed it"],
      [{ ...notSent, not_sent_reason: "provider_blocked" }, "Google doesn't allow it"],
      [{ ...notSent, not_sent_reason: "admin_blocked" }, "your Google administrator"],
      [{ ...notSent, not_sent_reason: "provider_day_limit" }, "the limit on requests to Google"],
    ])("%o says so", (state, text) => {
      decided({ from_own_account: true, ...state });
      expect(screen.getByRole("status")).toHaveTextContent(text);
    });
  });
});
