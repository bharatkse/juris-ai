import { z } from "zod";

import { COPY } from "@/constants/copy";
import { isChatStreamingEnabled } from "@/config/env";
import { buildChatFormData, type SendChatInput } from "@/features/chat/api";
import { AUTH_UNAUTHORIZED_EVENT, apiStream } from "@/lib/api/client";
import { ApiError, normalizeApiError } from "@/lib/api/errors";
import { isAbortError, parseSseJson, parseSseStream } from "@/lib/api/sse";
import type {
  ChatStreamComplete,
  ChatStreamCorrection,
  ChatStreamCorrectionReason,
  ChatStreamMessage,
} from "@/types/api";

const citationSchema = z.object({
  title: z.string(),
  source: z.string(),
  reference: z.string().nullish(),
  page: z.number().nullish(),
  snippet: z.string().nullish(),
});

const sourceSchema = z.object({
  title: z.string(),
  uri: z.string().nullish(),
  type: z.string().nullish(),
});

const usageSchema = z.object({
  provider: z.string().nullish(),
  model: z.string().nullish(),
  prompt_tokens: z.number(),
  completion_tokens: z.number(),
  total_tokens: z.number(),
  latency_ms: z.number().nullish(),
});

const approvalSchema = z
  .object({
    approval_id: z.string(),
    status: z.enum([
      "waiting",
      "approved",
      "rejected",
      "edited",
      "expired",
      "cancelled",
    ]),
    expires_at: z.string().optional(),
    agent_action_id: z.string().optional(),
    requested_by: z.string().optional(),
    created_at: z.string().optional(),
  })
  .passthrough();

const responseMetadataSchema = z
  .object({
    agents: z.array(z.string()).default([]),
    workflow: z.string().nullish(),
    approval: approvalSchema.nullish(),
    // Unknown values pass as a string; only "general_knowledge" gets a badge.
    answer_basis: z.string().nullish(),
    completeness: z.string().nullish(),
  })
  .passthrough();

const messageSchema = z.object({
  content: z.string(),
  is_final: z.literal(false),
  metadata: z
    .object({
      status: z.string(),
      phase: z.string().nullish(),
      // delta: append; snapshot: replace the draft (a provisional answer).
      mode: z.enum(["delta", "snapshot"]).nullish(),
    })
    .passthrough(),
});

// The turn's phase, sent whatever the provisional setting is, plus an SSE
// comment (": keep-alive") between events that parseSseStream drops.
const progressSchema = z.object({
  phase: z.string(),
  elapsed_ms: z.number().int().nonnegative(),
});

const correctionReasons = [
  "answer_replaced",
  "redacted",
  "blocked",
  "no_answer",
  "revising",
] as const;

const correctionSchema = z.object({
  content: z.string(),
  is_final: z.literal(false),
  metadata: z
    .object({
      status: z.literal("corrected"),
      mode: z.literal("snapshot"),
      // Unknown reasons from a newer API still apply the correction.
      reason: z.string(),
    })
    .passthrough(),
});

const completeSchema = z.object({
  content: z.string(),
  is_final: z.literal(true),
  metadata: z
    .object({
      status: z.literal("complete"),
      citations: z.array(citationSchema).default([]),
      sources: z.array(sourceSchema).default([]),
      usage: usageSchema,
      response_metadata: responseMetadataSchema,
      approval: approvalSchema.nullish(),
      conversation_id: z.string().min(1),
      user_message_id: z.string().min(1),
      assistant_message_id: z.string().min(1),
    })
    .passthrough(),
});

export type ChatStreamPhase = z.infer<typeof progressSchema>;

export interface ChatStreamProgress {
  status: string;
  phase?: string;
  draftContent: string;
  /** The draft is the answer before the final checks (may still change). */
  provisional?: boolean;
  /** Set once the final checks replaced the draft. */
  correction?: ChatStreamCorrectionReason | "other";
}

export interface SendChatStreamOptions {
  signal?: AbortSignal;
  onProgress?: (
    progress: ChatStreamProgress,
    event: ChatStreamMessage | ChatStreamCorrection | ChatStreamPhase,
  ) => void;
}

export function correctionReason(
  reason: string,
): ChatStreamCorrectionReason | "other" {
  return (correctionReasons as readonly string[]).includes(reason)
    ? (reason as ChatStreamCorrectionReason)
    : "other";
}

/** The draft after a `message` event, by its mode. */
export function applyStreamMessage(
  current: string,
  message: Pick<ChatStreamMessage, "content" | "metadata">,
): string {
  const mode = message.metadata.mode;
  if (mode === "snapshot") return message.content || current;
  if (mode === "delta") return `${current}${message.content}`;
  return accumulateStreamContent(current, message.content);
}

export function chatStreamingEnabled(
  configured = process.env.NEXT_PUBLIC_CHAT_STREAMING,
): boolean {
  return isChatStreamingEnabled(configured);
}

export function accumulateStreamContent(
  current: string,
  incoming: string,
): string {
  if (!incoming) return current;
  if (!current || incoming.startsWith(current)) return incoming;
  if (current.startsWith(incoming)) return current;
  if (current.endsWith(incoming)) return current;
  // Backend may send either a growing snapshot or a whitespace-prefixed delta.
  if (/^\s/u.test(incoming)) return `${current}${incoming}`;
  return incoming;
}

/** The detail goes to the console; the user sees a plain retry message. */
function streamProtocolError(detail: string, requestId?: string): ApiError {
  console.error(`[chat stream] ${detail}`, { requestId });
  return new ApiError({
    code: "STREAM_PROTOCOL_ERROR",
    message: COPY.answerFailed,
    httpStatus: 502,
    requestId,
  });
}

async function readPayload(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function validateEvent<T>(
  schema: z.ZodType<T>,
  value: unknown,
  eventName: string,
  requestId?: string,
): T {
  const result = schema.safeParse(value);
  if (result.success) return result.data;
  throw streamProtocolError(
    `Juris AI returned an invalid ${eventName} stream event.`,
    requestId,
  );
}

export async function sendChatStream(
  input: SendChatInput,
  options: SendChatStreamOptions = {},
): Promise<ChatStreamComplete> {
  let response: Response;
  try {
    response = await apiStream("/api/backend/chat/stream", {
      method: "POST",
      body: buildChatFormData(input),
      headers: { Accept: "text/event-stream" },
      signal: options.signal,
    });
  } catch (error) {
    if (isAbortError(error) || options.signal?.aborted) throw error;
    if (error instanceof ApiError) throw error;
    throw new ApiError({
      code: "NETWORK_ERROR",
      message: "Could not reach Juris AI. Check your connection and try again.",
      httpStatus: 0,
    });
  }

  const requestId = response.headers.get("x-request-id") ?? undefined;
  if (!response.ok) {
    const payload = await readPayload(response);
    if (response.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new Event(AUTH_UNAUTHORIZED_EVENT));
    }
    throw new ApiError(
      normalizeApiError(
        payload,
        response.status,
        requestId,
        response.headers.get("retry-after"),
      ),
    );
  }

  if (
    !response.headers
      .get("content-type")
      ?.toLowerCase()
      .startsWith("text/event-stream") ||
    !response.body
  ) {
    throw streamProtocolError(
      "Juris AI did not return a readable event stream.",
      requestId,
    );
  }

  let draftContent = "";
  let provisional = false;
  let correction: ChatStreamProgress["correction"];
  for await (const event of parseSseStream(response.body, options.signal)) {
    if (
      !["progress", "message", "correction", "complete", "error"].includes(
        event.event,
      )
    ) {
      continue;
    }
    const payload = parseSseJson<unknown>(event, requestId);

    if (event.event === "progress") {
      // Informational only: a malformed one is skipped, never an error.
      const parsed = progressSchema.safeParse(payload);
      if (parsed.success) {
        options.onProgress?.(
          {
            status: "working",
            phase: parsed.data.phase,
            draftContent,
            provisional,
            correction,
          },
          parsed.data,
        );
      }
      continue;
    }

    if (event.event === "message") {
      const message = validateEvent(
        messageSchema,
        payload,
        "message",
        requestId,
      ) as ChatStreamMessage;
      draftContent = applyStreamMessage(draftContent, message);
      if (message.metadata.status === "provisional") {
        provisional = true;
        correction = undefined;
      }
      options.onProgress?.(
        {
          status: message.metadata.status,
          phase: message.metadata.phase ?? undefined,
          draftContent,
          provisional,
          correction,
        },
        message,
      );
      continue;
    }

    if (event.event === "correction") {
      const corrected = validateEvent(
        correctionSchema,
        payload,
        "correction",
        requestId,
      ) as ChatStreamCorrection;
      // Replace in place (no clearing first): no flicker, no duplicate text.
      draftContent = corrected.content;
      correction = correctionReason(corrected.metadata.reason);
      provisional = false;
      options.onProgress?.(
        {
          status: corrected.metadata.status,
          phase: correction === "revising" ? "revising" : undefined,
          draftContent,
          provisional,
          correction,
        },
        corrected,
      );
      continue;
    }

    if (event.event === "complete") {
      const complete = validateEvent(
        completeSchema,
        payload,
        "complete",
        requestId,
      ) as ChatStreamComplete;
      if (complete.metadata.conversation_id !== input.conversationId) {
        throw streamProtocolError(
          "Juris AI completed a different conversation than requested.",
          requestId,
        );
      }
      return complete;
    }

    if (event.event === "error") {
      throw new ApiError(normalizeApiError(payload, 500, requestId));
    }
  }

  throw streamProtocolError(
    "The Juris AI stream ended before a complete event.",
    requestId,
  );
}
