import { afterEach, describe, expect, it, vi } from "vitest";

import {
  accumulateStreamContent,
  applyStreamMessage,
  chatStreamingEnabled,
  sendChatStream,
  type ChatStreamProgress,
} from "@/features/chat/stream";
import { COPY } from "@/constants/copy";

const complete = {
  content: "Final canonical answer.",
  is_final: true,
  metadata: {
    status: "complete",
    citations: [],
    sources: [],
    usage: {
      prompt_tokens: 10,
      completion_tokens: 20,
      total_tokens: 30,
    },
    response_metadata: { agents: ["legal"], workflow: "research" },
    conversation_id: "conv_1",
    user_message_id: "user_message_1",
    assistant_message_id: "assistant_message_1",
  },
};

function sseResponse(blocks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const block of blocks) controller.enqueue(encoder.encode(block));
        controller.close();
      },
    }),
    {
      headers: {
        "content-type": "text/event-stream; charset=utf-8",
        "x-request-id": "req-stream",
      },
    },
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("sendChatStream", () => {
  it("defaults streaming on and supports an explicit false fallback", () => {
    expect(chatStreamingEnabled(undefined)).toBe(true);
    expect(chatStreamingEnabled("false")).toBe(false);
    expect(chatStreamingEnabled("FALSE")).toBe(false);
  });

  it("accumulates delta and cumulative future chunks safely", () => {
    expect(accumulateStreamContent("", "Hi")).toBe("Hi");
    expect(accumulateStreamContent("Hello", "Hello")).toBe("Hello");
    expect(accumulateStreamContent("Hello", " world")).toBe("Hello world");
    expect(accumulateStreamContent("Hello world", "world")).toBe("Hello world");
  });

  it("reports lifecycle and progressive content before canonical completion", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          `event: message\r\ndata: ${JSON.stringify({
            content: "Hi",
            is_final: false,
            metadata: { status: "working", phase: "planning_and_research" },
          })}\r\n\r\n`,
          `event: message\ndata: ${JSON.stringify({
            content: "Hello",
            is_final: false,
            metadata: { status: "working", phase: "drafting" },
          })}\n\n`,
          `event: message\ndata: ${JSON.stringify({
            content: " world",
            is_final: false,
            metadata: { status: "working", phase: "drafting" },
          })}\n\n`,
          `event: complete\ndata: ${JSON.stringify(complete)}`,
        ]),
      ),
    );
    const drafts: string[] = [];

    const result = await sendChatStream(
      { conversationId: "conv_1", message: "Question", files: [] },
      { onProgress: (progress) => drafts.push(progress.draftContent) },
    );

    expect(drafts).toEqual(["Hi", "Hello", "Hello world"]);
    expect(result.content).toBe("Final canonical answer.");
    expect(result.metadata.assistant_message_id).toBe("assistant_message_1");
  });

  it("reports progress phases, skips keep-alive comments and malformed progress", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          `event: progress\ndata: ${JSON.stringify({ phase: "planning", elapsed_ms: 3 })}\n\n`,
          ": keep-alive\n\n",
          `event: progress\ndata: ${JSON.stringify({ phase: "drafting" })}\n\n`,
          `event: progress\ndata: ${JSON.stringify({ phase: "reviewing", elapsed_ms: 41000 })}\n\n`,
          ": keep-alive\n\n",
          `event: message\ndata: ${JSON.stringify({
            content: "Answer",
            is_final: false,
            metadata: { status: "streaming", mode: "delta" },
          })}\n\n`,
          `event: complete\ndata: ${JSON.stringify(complete)}\n\n`,
        ]),
      ),
    );
    const seen: ChatStreamProgress[] = [];

    const result = await sendChatStream(
      { conversationId: "conv_1", message: "Question", files: [] },
      { onProgress: (progress) => seen.push(progress) },
    );

    expect(seen.map((p) => [p.status, p.phase])).toEqual([
      ["working", "planning"],
      ["working", "reviewing"],
      ["streaming", undefined],
    ]);
    expect(seen.at(-1)?.draftContent).toBe("Answer");
    expect(result.content).toBe("Final canonical answer.");
  });

  it("normalizes HTTP error envelopes and Retry-After", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            success: false,
            error: {
              code: "RATE_LIMIT_EXCEEDED",
              message: "Slow down.",
            },
          }),
          {
            status: 429,
            headers: {
              "content-type": "application/json",
              "retry-after": "9",
            },
          },
        ),
      ),
    );

    await expect(
      sendChatStream({
        conversationId: "conv_1",
        message: "Question",
        files: [],
      }),
    ).rejects.toMatchObject({
      code: "RATE_LIMIT_EXCEEDED",
      retryAfterSeconds: 9,
    });
  });

  it("aborts neutrally distinguishable from protocol failures", async () => {
    const encoder = new TextEncoder();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(
                encoder.encode(
                  `event: message\ndata: ${JSON.stringify({
                    content: "",
                    is_final: false,
                    metadata: { status: "working", phase: "planning" },
                  })}\n\n`,
                ),
              );
            },
          }),
          { headers: { "content-type": "text/event-stream" } },
        ),
      ),
    );
    const controller = new AbortController();

    await expect(
      sendChatStream(
        { conversationId: "conv_1", message: "Question", files: [] },
        {
          signal: controller.signal,
          onProgress: () => controller.abort(),
        },
      ),
    ).rejects.toMatchObject({ name: "AbortError" });
  });

  it("surfaces SSE error events instead of a protocol hang", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          `event: error\ndata: ${JSON.stringify({
            success: false,
            error: {
              code: "CLIENT_CONNECTION_ERROR",
              message:
                "Cannot reach Ollama at http://ollama:11434. Start the Ollama service, or set GROQ_API_KEY in .env.",
            },
            metadata: { request_id: "req-stream" },
          })}\n\n`,
        ]),
      ),
    );

    await expect(
      sendChatStream({
        conversationId: "conv_1",
        message: "Question",
        files: [],
      }),
    ).rejects.toMatchObject({
      code: "CLIENT_CONNECTION_ERROR",
      message:
        "Cannot reach Ollama at http://ollama:11434. Start the Ollama service, or set GROQ_API_KEY in .env.",
    });
  });

  it("shows a plain retry message for a broken stream and logs the detail", async () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const bad = [
      sseResponse([`event: complete\ndata: {not-json\n\n`]),
      sseResponse([
        `event: complete\ndata: ${JSON.stringify({ content: 1 })}\n\n`,
      ]),
      new Response("not a stream", {
        headers: { "content-type": "text/plain", "x-request-id": "req-stream" },
      }),
    ];
    for (const response of bad) {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
      await expect(
        sendChatStream({ conversationId: "conv_1", message: "Q", files: [] }),
      ).rejects.toMatchObject({
        message: COPY.answerFailed,
        requestId: "req-stream",
      });
    }
    expect(log.mock.calls.map((call) => String(call[0]))).toEqual([
      "[chat stream] malformed complete event data",
      "[chat stream] Juris AI returned an invalid complete stream event.",
      "[chat stream] Juris AI did not return a readable event stream.",
    ]);
    log.mockRestore();
  });

  function sse(event: string, data: unknown): string {
    return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
  }

  async function run(blocks: string[]): Promise<ChatStreamProgress[]> {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(sseResponse(blocks)));
    const seen: ChatStreamProgress[] = [];
    await sendChatStream(
      { conversationId: "conv_1", message: "Question", files: [] },
      { onProgress: (progress) => seen.push(progress) },
    );
    return seen;
  }

  it("appends delta slices verbatim, even ones that start mid-sentence", () => {
    // The backend's 48-char slices: the old heuristic replaced the draft
    // with a slice that didn't start with whitespace.
    let draft = "";
    for (const content of ["this is general ", "information, not a source."]) {
      draft = applyStreamMessage(draft, {
        content,
        metadata: { status: "streaming", mode: "delta" },
      });
    }
    expect(draft).toBe("this is general information, not a source.");
  });

  it("keeps progress events from touching the draft and replaces it with a provisional snapshot", async () => {
    const seen = await run([
      sse("message", {
        content: "",
        is_final: false,
        metadata: { status: "working", phase: "planning" },
      }),
      sse("message", {
        content: "First draft.",
        is_final: false,
        metadata: { status: "provisional", mode: "snapshot" },
      }),
      sse("message", {
        content: "",
        is_final: false,
        metadata: { status: "working", phase: "checking" },
      }),
      sse("message", {
        content: "Second draft.",
        is_final: false,
        metadata: { status: "provisional", mode: "snapshot" },
      }),
      sse("complete", complete),
    ]);

    expect(seen.map((p) => [p.phase ?? p.status, p.draftContent])).toEqual([
      ["planning", ""],
      ["provisional", "First draft."],
      ["checking", "First draft."],
      ["provisional", "Second draft."],
    ]);
    expect(seen[3].provisional).toBe(true);
    expect(seen[3].correction).toBeUndefined();
  });

  it("replaces the draft with a correction and reports its reason", async () => {
    const seen = await run([
      sse("message", {
        content: "Unverified draft.",
        is_final: false,
        metadata: { status: "provisional", mode: "snapshot" },
      }),
      sse("correction", {
        content: "I couldn't verify an answer.",
        is_final: false,
        metadata: {
          status: "corrected",
          mode: "snapshot",
          reason: "answer_replaced",
        },
      }),
      sse("complete", { ...complete, content: "" }),
    ]);

    const last = seen.at(-1)!;
    expect(last.draftContent).toBe("I couldn't verify an answer.");
    expect(last.correction).toBe("answer_replaced");
    expect(last.provisional).toBe(false);
  });

  it("withdraws a draft while revising and accepts an unknown correction reason", async () => {
    const seen = await run([
      sse("message", {
        content: "Blocked draft.",
        is_final: false,
        metadata: { status: "provisional", mode: "snapshot" },
      }),
      sse("correction", {
        content: "",
        is_final: false,
        metadata: { status: "corrected", mode: "snapshot", reason: "revising" },
      }),
      sse("message", {
        content: "New draft.",
        is_final: false,
        metadata: { status: "provisional", mode: "snapshot" },
      }),
      sse("correction", {
        content: "Final text.",
        is_final: false,
        metadata: {
          status: "corrected",
          mode: "snapshot",
          reason: "from_the_future",
        },
      }),
      sse("complete", complete),
    ]);

    expect(seen.map((p) => p.draftContent)).toEqual([
      "Blocked draft.",
      "",
      "New draft.",
      "Final text.",
    ]);
    expect(seen[1].phase).toBe("revising");
    expect(seen[2].correction).toBeUndefined();
    expect(seen[3].correction).toBe("other");
  });
});
