import { chatErrorMessage } from "@/features/chat/error-copy";
import { formatResetTime, windowName } from "@/features/usage/format";
import type { NormalizedApiError } from "@/lib/api/errors";

export interface ChatErrorPresentation {
  kind: "rate" | "usage" | "general";
  title: string;
  message: string;
  retryable: boolean;
  retryAfterSeconds?: number;
}

function capitalize(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

export function getChatErrorPresentation(
  error: NormalizedApiError,
  now: Date = new Date(),
): ChatErrorPresentation {
  if (error.code === "RATE_LIMIT_EXCEEDED") {
    return {
      kind: "rate",
      title: "Request limit reached",
      message: "Too many requests this minute. Wait and try again.",
      retryable: true,
      retryAfterSeconds: error.retryAfterSeconds,
    };
  }

  if (error.code === "USAGE_LIMIT_REACHED") {
    const limit = error.usageLimit;
    const resets = limit ? formatResetTime(limit.resetsAt, now) : "";
    if (limit === undefined || !resets) {
      return {
        kind: "usage",
        title: "Usage limit reached",
        message: chatErrorMessage(error.code),
        retryable: false,
      };
    }
    const name = windowName(limit.quotaWindow);
    return {
      kind: "usage",
      title: `${capitalize(name)} usage limit reached`,
      message: `You've used your ${name} allowance. You can send again ${resets}.`,
      retryable: false,
    };
  }

  // Never error.message: the server's text can name hosts or settings.
  return {
    kind: "general",
    title: "Juris AI could not complete this request",
    message: chatErrorMessage(error.code),
    retryable: true,
  };
}

export function remainingRetrySeconds(
  retryAfterSeconds: number | undefined,
  elapsedSeconds: number,
): number {
  if (retryAfterSeconds === undefined) return 0;
  return Math.max(0, retryAfterSeconds - elapsedSeconds);
}
