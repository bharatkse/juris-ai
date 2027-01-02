// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApprovalCard } from "@/features/approvals/components/approval-card";
import type { ApprovalMetadata } from "@/types/api";

afterEach(cleanup);

describe("ApprovalCard", () => {
  it("shows payload JSON and approve, reject, and edit", async () => {
    const onDecision = vi.fn().mockResolvedValue(undefined);
    render(
      <ApprovalCard
        approval={{
          approval_id: "approval_1",
          status: "waiting",
          expires_at: "2099-01-01T00:00:00Z",
          payload: { tool: "email_send", to: "a@b.c" },
        }}
        onDecision={onDecision}
      />,
    );

    expect(
      screen.getByRole("heading", { name: "Approval required" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/email_send/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /edit/i })).toBeInTheDocument();

    await userEvent
      .setup()
      .type(screen.getByLabelText("Decision reason (optional)"), "Reviewed");
    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Approve" }));

    expect(onDecision).toHaveBeenCalledWith("approve", { reason: "Reviewed" });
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
    expect(onResume).toHaveBeenCalledOnce();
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
});
