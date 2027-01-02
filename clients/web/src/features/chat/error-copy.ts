/**
 * What the chat shows for a failed request or turn: copy chosen by error
 * code, never the server's message. Server messages can name hosts, URLs,
 * settings or exception text; `logChatError` sends them to the console only.
 */

export const CHAT_ERROR_FALLBACK = "Something went wrong. Please try again.";

const SERVICE_UNAVAILABLE =
  "The legal research service is unavailable right now. Please try again shortly.";
const TOO_SLOW = "The answer took too long and was stopped.";

export const CHAT_ERROR_COPY: Readonly<Record<string, string>> = {
  // The turn
  EXECUTION_TIMEOUT: TOO_SLOW,
  PLANNING_TIMEOUT: "Planning the research took too long.",
  PLANNING_UNAVAILABLE: "The research service was unavailable.",
  PLANNING_LOCAL_MODEL_UNAVAILABLE: "The research service was unavailable.",
  INPUT_REJECTED:
    "This message looked like an attempt to change the assistant's instructions, so it wasn't processed. Please rephrase your question.",
  INPUT_SCREENING_UNAVAILABLE:
    "Messages couldn't be checked right now. Please try again shortly.",
  OUTPUT_SCREENING_UNAVAILABLE:
    "The answer couldn't be checked before sending, so it wasn't shown. Please try again shortly.",
  RAG_UNAVAILABLE: "The document library can't be searched right now. Please try again shortly.",
  // Limits
  REQUEST_TOKEN_QUOTA_EXCEEDED: "This request needed more tokens than allowed.",
  USAGE_LIMIT_REACHED:
    "You've reached your usage limit. You can send again when it resets.",
  RATE_LIMIT_EXCEEDED: "Too many requests this minute. Wait and try again.",
  // Model and service connections
  CLIENT_CONNECTION_ERROR: SERVICE_UNAVAILABLE,
  CLIENT_SERVICE_UNAVAILABLE: SERVICE_UNAVAILABLE,
  CLIENT_CONFIGURATION_ERROR: SERVICE_UNAVAILABLE,
  CLIENT_AUTHENTICATION_ERROR: SERVICE_UNAVAILABLE,
  CLIENT_AUTHORIZATION_ERROR: SERVICE_UNAVAILABLE,
  CLIENT_PROVIDER_ERROR: SERVICE_UNAVAILABLE,
  CLIENT_RATE_LIMIT_ERROR: "The research service is busy. Please try again in a minute.",
  CLIENT_TIMEOUT: TOO_SLOW,
  CLIENT_REQUEST_TOO_LARGE: "This message is too long to process. Try shortening it.",
  // The message and its attachments
  VALIDATION_ERROR:
    "This message couldn't be sent. Check its length and attachments, then try again.",
  UPLOAD_TOO_LARGE: "An attachment is too large.",
  TOO_MANY_UPLOADS: "Too many attachments. Remove some and try again.",
  UPLOAD_UNSUPPORTED_TYPE: "One of the attachments is a file type that can't be read.",
  // Access
  UNAUTHORIZED: "Your session has ended. Sign in again.",
  FORBIDDEN: "You don't have access to this conversation.",
  CHAT_NOT_PERMITTED: "Your account isn't allowed to use the assistant. Ask an administrator.",
  RESOURCE_NOT_FOUND: "This conversation could not be found.",
  CONVERSATION_DELETED: "This conversation was deleted, so the answer wasn't saved.",
  // Approvals
  APPROVAL_NOT_FOUND: "This approval could not be found. Refresh the conversation.",
  APPROVAL_ALREADY_DECIDED: "This approval was already decided. Refresh the conversation.",
  APPROVAL_EXPIRED: "This approval has expired. Refresh the conversation.",
  APPROVAL_OUTCOME_UNKNOWN: "This may already have been sent. Check whether it arrived.",
  APPROVAL_RESUME_IN_PROGRESS: "This approval is being carried out. Wait a moment.",
  APPROVAL_SEND_EXPIRED: "This approval has expired. Ask again to send it.",
  APPROVAL_CONVERSATION_DELETED:
    "This conversation was deleted. Nothing more is sent from it.",
  APPROVAL_CONNECTION_REQUIRED:
    "Gmail isn't connected, so nothing was approved. Connect it in Settings first.",
  APPROVAL_NOTHING_TO_CONFIRM: "This was already answered. Refresh the conversation.",
  APPROVAL_RENEWAL_NOT_ALLOWED: "This can't be reviewed again. Refresh the conversation.",
  APPROVAL_RESUME_NOT_ALLOWED: "This approval can no longer be processed. Refresh the conversation.",
};

/** Copy for an error code; the generic fallback for an unknown or missing code. */
export function chatErrorMessage(code: string | null | undefined): string {
  return (code && CHAT_ERROR_COPY[code]) || CHAT_ERROR_FALLBACK;
}

/** The server's own detail, for developers: console only, never the page. */
export function logChatError(
  where: string,
  error: { code?: string; message?: string; httpStatus?: number; requestId?: string },
): void {
  console.error(`[chat] ${where}`, {
    code: error.code,
    httpStatus: error.httpStatus,
    requestId: error.requestId,
    message: error.message,
  });
}
