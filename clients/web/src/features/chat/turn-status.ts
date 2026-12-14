import type { Message } from "@/types/api";

/** How an assistant row that did not complete reads (design decision 3). */
export interface TurnStatusCopy {
  tone: "error" | "muted";
  title: string;
  message: string;
}

const FAILED_BY_CODE: Record<string, string> = {
  EXECUTION_TIMEOUT: "The answer took too long and was stopped.",
  INPUT_REJECTED:
    "This message looked like an attempt to change the assistant's instructions, so it wasn't processed. Please rephrase your question.",
  INPUT_SCREENING_UNAVAILABLE:
    "Messages couldn't be checked right now. Please try again shortly.",
  PLANNING_TIMEOUT: "Planning the research took too long.",
  PLANNING_UNAVAILABLE: "The research service was unavailable.",
  REQUEST_TOKEN_QUOTA_EXCEEDED: "This request needed more tokens than allowed.",
  TOKEN_QUOTA_EXCEEDED: "Your daily token quota is used up.",
};

export function turnStatusCopy(
  message: Pick<Message, "status" | "error_code">,
): TurnStatusCopy | null {
  if (message.status === "failed") {
    return {
      tone: "error",
      title: "This answer failed",
      message:
        (message.error_code && FAILED_BY_CODE[message.error_code]) ||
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
  return null;
}

/**
 * Failures that sending the same message again would only repeat: the
 * message itself was refused (review S6). Rephrasing is the way on.
 */
const NOT_RETRYABLE = new Set(["INPUT_REJECTED"]);

/**
 * The failed turn that may be retried: only the newest assistant row, and
 * only when it failed for a reason a retry can fix. Returns it with the
 * user message that started it.
 */
export function retryableTurn(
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
  if (assistant.status !== "failed") return null;
  if (assistant.error_code && NOT_RETRYABLE.has(assistant.error_code))
    return null;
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
