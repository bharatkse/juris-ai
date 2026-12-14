// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ChatErrorBanner } from "@/features/chat/components/quota-banner";
import { CHAT_ERROR_COPY } from "@/features/chat/error-copy";
import { ApiError } from "@/lib/api/errors";

const OLLAMA_MESSAGE =
  "Cannot reach Ollama at http://ollama:11434. Start the Ollama service, or set GROQ_API_KEY in .env.";
const LEAK = /ollama|11434|GROQ_API_KEY|\.env|https?:\/\//iu;

/** Visible text plus every attribute value (icons' xmlns aside). */
function pageText(root: HTMLElement): string {
  const attributes = [...root.querySelectorAll("*")].flatMap((element) =>
    [...element.attributes].filter((a) => a.name !== "xmlns").map((a) => a.value),
  );
  return [root.textContent ?? "", ...attributes].join("\n");
}

function renderBanner(code: string) {
  const error = new ApiError({
    code,
    message: OLLAMA_MESSAGE,
    httpStatus: 503,
    requestId: "req-503",
  });
  return render(
    <ChatErrorBanner
      error={error}
      retrying={false}
      onRetry={() => undefined}
      onBlockedChange={() => undefined}
    />,
  );
}

afterEach(cleanup);

describe("ChatErrorBanner", () => {
  it("shows copy for the code and keeps the server's message out of the DOM", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { container } = renderBanner("CLIENT_CONNECTION_ERROR");

    expect(screen.getByText(CHAT_ERROR_COPY.CLIENT_CONNECTION_ERROR)).toBeInTheDocument();
    expect(pageText(container)).not.toMatch(LEAK);
    expect(screen.getByText(/req-503/u)).toBeInTheDocument();
    expect(log).toHaveBeenCalledWith(
      "[chat] request failed",
      expect.objectContaining({ code: "CLIENT_CONNECTION_ERROR", message: OLLAMA_MESSAGE }),
    );
    log.mockRestore();
  });

  it("uses the generic fallback for an unknown code, still without the message", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { container } = renderBanner("NEW_BACKEND_CODE");

    expect(screen.getByText("Something went wrong. Please try again.")).toBeInTheDocument();
    expect(pageText(container)).not.toMatch(LEAK);
    log.mockRestore();
  });
});
