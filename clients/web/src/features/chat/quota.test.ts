import { describe, expect, it } from "vitest";

import { CHAT_ERROR_COPY, CHAT_ERROR_FALLBACK } from "@/features/chat/error-copy";
import {
  getChatErrorPresentation,
  remainingRetrySeconds,
} from "@/features/chat/quota";

const OLLAMA_MESSAGE =
  "Cannot reach Ollama at http://ollama:11434. Start the Ollama service, or set GROQ_API_KEY in .env.";
const LEAK = /ollama|11434|GROQ_API_KEY|\.env|https?:\/\//iu;

describe("quota presentation", () => {
  it("distinguishes minute rate limits and preserves retry delay", () => {
    expect(
      getChatErrorPresentation({
        code: "RATE_LIMIT_EXCEEDED",
        message: "backend copy",
        httpStatus: 429,
        retryAfterSeconds: 15,
      }),
    ).toEqual({
      kind: "rate",
      title: "Request limit reached",
      message: "Too many requests this minute. Wait and try again.",
      retryable: true,
      retryAfterSeconds: 15,
    });
    expect(remainingRetrySeconds(15, 6)).toBe(9);
  });

  it("does not invent a reset time for daily quota", () => {
    const result = getChatErrorPresentation({
      code: "TOKEN_QUOTA_EXCEEDED",
      message: "backend copy",
      httpStatus: 429,
    });
    expect(result.retryable).toBe(false);
    expect(result.message).toBe("Daily token quota reached. Try again tomorrow.");
    expect(result.message).not.toContain("midnight");
  });

  it("keeps general AI failures retryable, with fallback copy", () => {
    expect(
      getChatErrorPresentation({
        code: "AI_ERROR",
        message: "The model failed",
        httpStatus: 502,
        requestId: "req-1",
      }),
    ).toMatchObject({
      kind: "general",
      message: CHAT_ERROR_FALLBACK,
      retryable: true,
    });
  });

  it("never shows the server's message, only copy for the code", () => {
    const result = getChatErrorPresentation({
      code: "CLIENT_CONNECTION_ERROR",
      message: OLLAMA_MESSAGE,
      httpStatus: 503,
    });
    expect(result.message).toBe(CHAT_ERROR_COPY.CLIENT_CONNECTION_ERROR);
    expect(JSON.stringify(result)).not.toMatch(LEAK);
  });
});
