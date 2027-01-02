import { describe, expect, it } from "vitest";

import {
  approvalErrorText,
  approvalRefreshInterval,
  currentApproval,
  effectiveApprovalStatus,
  formatApprovalCountdown,
  secondsUntilApprovalExpiry,
} from "@/features/approvals/logic";
import { COPY } from "@/constants/copy";
import { ApiError } from "@/lib/api/errors";
import type { ApprovalMetadata } from "@/types/api";

const waiting: ApprovalMetadata = {
  approval_id: "approval_1",
  status: "waiting",
  expires_at: "2026-09-15T10:15:00Z",
};

describe("approval state", () => {
  it("formats an active expiry countdown", () => {
    const now = new Date("2026-09-15T10:00:00Z").getTime();
    const seconds = secondsUntilApprovalExpiry(waiting.expires_at, now);
    expect(seconds).toBe(900);
    expect(formatApprovalCountdown(seconds)).toBe("15:00");
    expect(effectiveApprovalStatus(waiting, now)).toBe("waiting");
  });

  it("turns a stale waiting approval into expired", () => {
    const now = new Date("2026-09-15T10:16:00Z").getTime();
    expect(effectiveApprovalStatus(waiting, now)).toBe("expired");
  });

  it("preserves a recorded decision", () => {
    expect(effectiveApprovalStatus({ ...waiting, status: "rejected" })).toBe(
      "rejected",
    );
  });
});

describe("the approval a card shows", () => {
  const decidedHere: ApprovalMetadata = {
    approval_id: "approval_1",
    status: "approved",
    send_outcome: "unknown",
    expires_at: "2026-09-15T10:15:00Z",
  };

  it("is the decision made here while the stored message still says waiting", () => {
    expect(
      currentApproval({ ...waiting, requested_by: "user_1" }, decidedHere),
    ).toMatchObject({ send_outcome: "unknown", requested_by: "user_1" });
  });

  it("is the stored one as soon as that is decided: a late result reaches the card", () => {
    const stored: ApprovalMetadata = {
      ...waiting,
      status: "approved",
      send_outcome: "sent",
    };
    expect(currentApproval(stored, decidedHere)).toBe(stored);
  });

  it("is the stored one without a decision made here", () => {
    expect(currentApproval(waiting, undefined)).toBe(waiting);
    expect(currentApproval(undefined, decidedHere)).toBeUndefined();
  });
});

describe("what a failed decision or retry says", () => {
  const error = (httpStatus: number, code: string, requestId?: string) =>
    new ApiError({ code, httpStatus, requestId, message: "host 10.0.0.1" });

  it.each([
    [error(0, "NETWORK_TIMEOUT"), COPY.approvalAnswerLost],
    [error(0, "NETWORK_ERROR"), COPY.approvalAnswerLost],
    // The proxy's or a gateway's: the API may still be at it.
    [error(503, "SERVICE_UNAVAILABLE"), COPY.approvalAnswerLost],
    [error(504, "GATEWAY_TIMEOUT"), COPY.approvalAnswerLost],
    [new TypeError("x"), COPY.approvalAnswerLost],
    [
      error(409, "APPROVAL_OUTCOME_UNKNOWN", "r1"),
      "This may already have been sent. Check whether it arrived.",
    ],
    [
      error(409, "APPROVAL_SEND_EXPIRED"),
      "This approval has expired. Ask again to send it.",
    ],
    [error(409, "APPROVAL_DRAFT_CHANGED"), COPY.approvalDraftChanged],
    [
      new ApiError({
        code: "APPROVAL_DRAFT_INVALID",
        httpStatus: 422,
        message: "no",
        fields: { to: ["Invalid value."] },
      }),
      "This can't be sent as it is. Check: To.",
    ],
    [error(403, "FORBIDDEN"), "You are not authorized to decide this approval."],
    [
      error(403, "CHAT_NOT_PERMITTED"),
      "Your account isn't allowed to use the assistant. Ask an administrator.",
    ],
    [
      error(500, "INTERNAL_SERVER_ERROR", "r2"),
      "Something went wrong. Please try again. Request ID r2.",
    ],
  ])("%o", (failure, text) => {
    expect(approvalErrorText(failure)).toBe(text);
  });
});

describe("refreshing until an approval settles", () => {
  const now = new Date("2026-09-15T10:20:00Z").getTime();
  const approval = (state: Partial<ApprovalMetadata>): ApprovalMetadata => ({
    ...waiting,
    status: "approved",
    ...state,
  });

  it.each<[Partial<ApprovalMetadata>, number | false]>([
    [{ send_outcome: "sending", resume_status: "in_progress" }, 3_000],
    [{ send_outcome: "sent", resume_status: "in_progress" }, 3_000],
    // Its result may still arrive, but not for ever.
    [{ send_outcome: "unknown", resume_status: "failed" }, 15_000],
    [{ send_outcome: "unknown", expires_at: "2026-09-15T10:00:00Z" }, false],
    [{ send_outcome: "unknown", expires_at: undefined }, false],
    [{ send_outcome: "sent", resume_status: "completed" }, false],
    [{ send_outcome: "not_sent", resume_status: "failed" }, false],
    [{ status: "waiting" }, false],
  ])("%o every %s ms", (state, interval) => {
    expect(
      approvalRefreshInterval([approval({ status: "waiting" }), approval(state)], now),
    ).toBe(interval);
  });

  it("never without approvals", () => {
    expect(approvalRefreshInterval([], now)).toBe(false);
  });
});
