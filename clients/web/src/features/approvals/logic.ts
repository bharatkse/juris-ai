import { COPY } from "@/constants/copy";
import type { ApprovalMetadata, ApprovalStatus } from "@/types/api";

export function secondsUntilApprovalExpiry(
  expiresAt: string | undefined,
  now = Date.now(),
): number | null {
  if (!expiresAt) return null;
  const timestamp = new Date(expiresAt).getTime();
  if (!Number.isFinite(timestamp)) return null;
  return Math.max(0, Math.ceil((timestamp - now) / 1000));
}

export function effectiveApprovalStatus(
  approval: ApprovalMetadata,
  now = Date.now(),
): ApprovalStatus {
  if (
    approval.status === "waiting" &&
    secondsUntilApprovalExpiry(approval.expires_at, now) === 0
  ) {
    return "expired";
  }
  return approval.status;
}

/** How a decided approval went, when there is more to say than its status. */
export function approvalOutcome(
  approval: ApprovalMetadata,
): { text: string; tone: "done" | "busy" | "problem" } | null {
  if (approval.status === "cancelled") return null;
  switch (approval.send_outcome) {
    case "sending":
      return { text: COPY.approvalSending, tone: "busy" };
    case "sent":
      return approval.can_retry
        ? { text: COPY.approvalSentRetry, tone: "problem" }
        : { text: COPY.approvalSent, tone: "done" };
    case "not_sent":
      return {
        text: approval.can_retry
          ? COPY.approvalNotSent
          : COPY.approvalNotSentExpired,
        tone: "problem",
      };
    case "refused":
      return { text: COPY.approvalRefused, tone: "problem" };
    case "unknown":
      return { text: COPY.approvalOutcomeUnknown, tone: "problem" };
    default:
      return approval.can_retry
        ? { text: COPY.approvalResumeFailed, tone: "problem" }
        : null;
  }
}

/**
 * The approval to show. The stored message carries its current state, except
 * while it still says "waiting": a decision just made here is newer.
 */
export function currentApproval(
  stored: ApprovalMetadata | null | undefined,
  decidedHere: ApprovalMetadata | undefined,
): ApprovalMetadata | null | undefined {
  return stored?.status === "waiting" && decidedHere
    ? { ...stored, ...decidedHere }
    : stored;
}

const SETTLING_REFRESH_MS = 3_000;
const LATE_RESULT_REFRESH_MS = 15_000;
const LATE_RESULT_WINDOW_MS = 10 * 60_000;

/**
 * How often to reload the messages these approvals are on: while one is being
 * carried out, and for a while after "unknown", whose result may still come.
 */
export function approvalRefreshInterval(
  approvals: readonly ApprovalMetadata[],
  now = Date.now(),
): number | false {
  if (
    approvals.some(
      (approval) =>
        approval.send_outcome === "sending" ||
        approval.resume_status === "in_progress",
    )
  ) {
    return SETTLING_REFRESH_MS;
  }
  return approvals.some(
    (approval) =>
      approval.send_outcome === "unknown" &&
      now < new Date(approval.expires_at ?? "").getTime() + LATE_RESULT_WINDOW_MS,
  )
    ? LATE_RESULT_REFRESH_MS
    : false;
}

export function formatApprovalCountdown(seconds: number | null): string | null {
  if (seconds === null) return null;
  const minutes = Math.floor(seconds / 60);
  const remainder = String(seconds % 60).padStart(2, "0");
  return `${minutes}:${remainder}`;
}
