import { CHAT_ERROR_COPY } from "@/features/chat/error-copy";
import type { Message } from "@/types/api";

/**
 * How an assistant row that did not complete reads (design decision 3),
 * and one that completed without a full answer: the text stopped early, may
 * list too few items, or the turn ran out of time.
 */
export interface TurnStatusCopy {
  tone: "error" | "muted";
  title: string;
  message: string;
}

export function turnStatusCopy(
  message: Pick<Message, "status" | "error_code"> &
    Partial<Pick<Message, "metadata">>,
): TurnStatusCopy | null {
  if (message.status === "failed") {
    return {
      tone: "error",
      title: "This answer failed",
      message:
        (message.error_code && CHAT_ERROR_COPY[message.error_code]) ||
        "Something went wrong before the answer was finished.",
    };
  }
  if (message.status === "cancelled") {
    return {
      tone: "muted",
      title: "Stopped",
      message: "Generation was stopped before an answer was written.",
    };
  }
  if (message.status === "streaming") {
    return {
      tone: "muted",
      title: "Still working",
      message: "This answer is still being written. Refresh to see it.",
    };
  }
  if (
    message.status === "incomplete" ||
    message.metadata?.completeness === "incomplete"
  ) {
    return {
      tone: "muted",
      title: "This answer is incomplete",
      message:
        "It stopped before it was finished. Try again, or ask a narrower question.",
    };
  }
  if (message.metadata?.completeness === "list_may_be_short") {
    return {
      tone: "muted",
      title: "This answer may not list every item",
      message: "Check its sources for the full list.",
    };
  }
  if (message.metadata?.termination_reason === "partial_timeout") {
    return {
      tone: "muted",
      title: "Incomplete answer",
      message:
        "This question ran out of time before the answer was finished, so it isn't a full answer. Try again, or ask a narrower question.",
    };
  }
  return null;
}

/**
 * Failures that sending the same message again would only repeat: the
 * message itself was refused (review S6). Rephrasing is the way on.
 */
const NOT_RETRYABLE = new Set(["INPUT_REJECTED"]);

/** The newest assistant row and the user message that started it. */
export function latestTurn(
  messages: readonly Message[],
): { assistant: Message; user: Message } | null {
  let assistantIndex = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "assistant") {
      assistantIndex = index;
      break;
    }
  }
  if (assistantIndex < 0) return null;
  const assistant = messages[assistantIndex];
  const user =
    (assistant.parent_message_id
      ? messages.find((item) => item.id === assistant.parent_message_id)
      : undefined) ??
    messages
      .slice(0, assistantIndex)
      .reverse()
      .find((item) => item.role === "user");
  if (!user || user.role !== "user" || !user.content.trim()) return null;
  return { assistant, user };
}

/**
 * The turn that may be retried: only the newest assistant row. A failed one
 * only when it failed for a reason a retry can fix (its notice offers
 * Retry); a finished one too (`finished`, the answer's Retry action, which
 * asks the same question again). Returns it with the user message that
 * started it.
 */
export function retryableTurn(
  messages: readonly Message[],
  { finished = false }: { finished?: boolean } = {},
): { assistant: Message; user: Message } | null {
  const turn = latestTurn(messages);
  if (!turn) return null;
  const { assistant } = turn;
  if (assistant.status === "failed") {
    if (assistant.error_code && NOT_RETRYABLE.has(assistant.error_code))
      return null;
    return turn;
  }
  const done =
    !assistant.status ||
    assistant.status === "complete" ||
    assistant.status === "incomplete";
  return finished && done ? turn : null;
}
