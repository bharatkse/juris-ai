import { describe, expect, it, vi } from "vitest";

import {
  CHAT_ERROR_COPY,
  CHAT_ERROR_FALLBACK,
  chatErrorMessage,
  logChatError,
} from "@/features/chat/error-copy";

const LEAK = /ollama|groq|11434|GROQ_API_KEY|\.env|https?:\/\/|localhost|traceback|exception/iu;

describe("chat error copy", () => {
  it("maps known codes and falls back for unknown or missing ones", () => {
    expect(chatErrorMessage("EXECUTION_TIMEOUT")).toBe(CHAT_ERROR_COPY.EXECUTION_TIMEOUT);
    expect(chatErrorMessage("SOMETHING_NEW")).toBe(CHAT_ERROR_FALLBACK);
    expect(chatErrorMessage(undefined)).toBe(CHAT_ERROR_FALLBACK);
    expect(chatErrorMessage(null)).toBe(CHAT_ERROR_FALLBACK);
  });

  it("names no host, provider, setting or exception in any copy", () => {
    for (const copy of [...Object.values(CHAT_ERROR_COPY), CHAT_ERROR_FALLBACK]) {
      expect(copy).not.toMatch(LEAK);
    }
  });

  it("logs the server's detail to the console", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    logChatError("request failed", {
      code: "CLIENT_CONNECTION_ERROR",
      message: "Cannot reach Ollama at http://ollama:11434.",
      httpStatus: 503,
      requestId: "req-1",
    });
    expect(log).toHaveBeenCalledWith("[chat] request failed", {
      code: "CLIENT_CONNECTION_ERROR",
      httpStatus: 503,
      requestId: "req-1",
      message: "Cannot reach Ollama at http://ollama:11434.",
    });
    log.mockRestore();
  });
});
