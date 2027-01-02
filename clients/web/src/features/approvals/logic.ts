import { COPY } from "@/constants/copy";
import { fieldLabel } from "@/features/approvals/draft";
import { chatErrorMessage } from "@/features/chat/error-copy";
import { formatResetTime } from "@/features/usage/format";
import { ApiError } from "@/lib/api/errors";
import type {
  ApprovalMetadata,
  ApprovalStatus,
  NotSentReason,
} from "@/types/api";

const NOT_SENT_COPY: Record<NotSentReason, string> = {
  user_hour_limit: COPY.approvalNotSentUserLimit,
  user_day_limit: COPY.approvalNotSentUserLimit,
  global_day_limit: COPY.approvalNotSentGlobalLimit,
  send_count_unavailable: COPY.approvalNotSentUnchecked,
  approval_unavailable: COPY.approvalNotSentUnchecked,
  sends_blocked: COPY.approvalNotSentBlocked,
  approval_missing: COPY.approvalNotSentUnconfirmed,
  approval_mismatch: COPY.approvalNotSentUnconfirmed,
  approval_token_refused: COPY.approvalNotSentUnconfirmed,
  direct_send_refused: COPY.approvalNotSentSetup,
  connection_ended: COPY.approvalNotSentConnectionEnded,
  connection_changed: COPY.approvalNotSentConnectionChanged,
  connection_unavailable: COPY.approvalNotSentGmailUnavailable,
  recipient_not_allowed: COPY.approvalNotSentRecipient,
  recipient_is_sender: COPY.approvalNotSentToSelf,
  message_invalid: COPY.approvalNotSentInvalid,
  provider_day_limit: COPY.approvalNotSentGoogleLimit,
  confirmation_mismatch: COPY.approvalNotSentMismatch,
  confirmation_repeated: COPY.approvalNotSentRepeated,
  confirmation_expired: COPY.approvalNotSentUnanswered,
  provider_blocked: COPY.approvalNotSentGoogle,
  admin_blocked: COPY.approvalNotSentAdmin,
  user_declined: COPY.approvalDeclined,
};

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

/** Milliseconds until a send limit has room again; 0 when a retry may go out now. */
export function approvalRetryWait(
  approval: ApprovalMetadata,
  now = Date.now(),
): number {
  const retryAt = new Date(approval.retry_at ?? "").getTime();
  return approval.send_outcome === "not_sent" && Number.isFinite(retryAt)
    ? Math.max(0, retryAt - now)
    : 0;
}

/** Why an approved message that can still be sent was not. */
function notSentText(approval: ApprovalMetadata, now: number): string {
  const reason = approval.not_sent_reason;
  // A reason this version doesn't know yet says no more than none.
  const text = (reason && NOT_SENT_COPY[reason]) || COPY.approvalNotSent;
  if (!approval.retry_at) return text;
  return approvalRetryWait(approval, now) > 0
    ? `${text} You can retry ${formatResetTime(approval.retry_at, new Date(now))}.`
    : COPY.approvalNotSent;
}

/** How a decided approval went, when there is more to say than its status. */
export function approvalOutcome(
  approval: ApprovalMetadata,
  now = Date.now(),
): { text: string; tone: "done" | "busy" | "problem" } | null {
  if (approval.status === "cancelled") return null;
  switch (approval.send_outcome) {
    case "sending":
      return { text: COPY.approvalSending, tone: "busy" };
    case "needs_confirmation": {
      const reason = approval.not_sent_reason;
      return {
        text:
          (reason && NOT_SENT_COPY[reason]) || COPY.approvalNeedsConfirmation,
        tone: "busy",
      };
    }
    case "sent":
      return approval.can_retry
        ? { text: COPY.approvalSentRetry, tone: "problem" }
        : {
            text: approval.from_own_account
              ? COPY.approvalAcceptedByGmail
              : COPY.approvalSent,
            tone: "done",
          };
    case "not_sent":
      return {
        text:
          approval.can_retry ||
          approval.can_renew ||
          approval.not_sent_reason === "confirmation_expired"
            ? notSentText(approval, now)
            : COPY.approvalNotSentExpired,
        tone: "problem",
      };
    case "refused":
      return approval.not_sent_reason === "user_declined"
        ? { text: COPY.approvalDeclined, tone: "done" }
        : { text: COPY.approvalRefused, tone: "problem" };
    case "unknown":
      return {
        text: approval.can_retry
          ? `${COPY.approvalOutcomeUnknown} ${COPY.approvalCheckAgain}`
          : COPY.approvalOutcomeUnknown,
        tone: "problem",
      };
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

/**
 * What the card says when a decision or a retry failed. Without an answer from
 * the API nothing is known: the message may be on its way, so it isn't called
 * a failure, and the stored state tells (the history is loaded again).
 */
export function approvalErrorText(error: unknown): string {
  if (!(error instanceof ApiError)) return COPY.approvalAnswerLost;
  // Before its status: the API did answer.
  if (error.code === "CONNECTIONS_UNAVAILABLE") return COPY.gmailUnavailable;
  if (error.httpStatus === 0 || [502, 503, 504].includes(error.httpStatus)) {
    return COPY.approvalAnswerLost;
  }
  if (error.httpStatus === 403 && error.code === "FORBIDDEN") {
    return "You are not authorized to decide this approval.";
  }
  if (error.code === "APPROVAL_DRAFT_CHANGED") return COPY.approvalDraftChanged;
  if (error.code === "APPROVAL_DRAFT_INVALID") {
    const names = Object.keys(error.fields ?? {}).map(fieldLabel);
    return `${COPY.approvalDraftInvalid} ${names.join(", ")}.`;
  }
  if (error.httpStatus === 422) {
    return "This approval can no longer be processed. Refresh the conversation.";
  }
  const text = chatErrorMessage(error.code);
  return error.httpStatus >= 500 && error.requestId
    ? `${text} Request ID ${error.requestId}.`
    : text;
}

/** Why the message of an approval isn't shown. */
export function approvalDraftErrorText(
  error: unknown,
  otherwise: string = COPY.approvalDraftFailed,
): string {
  if (error instanceof ApiError && error.code === "CONNECTIONS_UNAVAILABLE") {
    return COPY.gmailUnavailable;
  }
  return error instanceof ApiError &&
    (error.code.startsWith("APPROVAL_") || error.code === "UNAUTHORIZED")
    ? chatErrorMessage(error.code)
    : otherwise;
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
