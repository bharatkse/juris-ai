import { describe, expect, it } from "vitest";

import {
  approvalRefreshInterval,
  currentApproval,
  effectiveApprovalStatus,
  formatApprovalCountdown,
  secondsUntilApprovalExpiry,
} from "@/features/approvals/logic";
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
      currentApproval({ ...waiting, payload: { to: "a@b.c" } }, decidedHere),
    ).toMatchObject({ send_outcome: "unknown", payload: { to: "a@b.c" } });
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
