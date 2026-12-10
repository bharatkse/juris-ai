import { describe, expect, it } from "vitest";

import { retryableTurn, turnStatusCopy } from "@/features/chat/turn-status";
import type { Message } from "@/types/api";

function message(
  id: string,
  role: Message["role"],
  status: Message["status"] = "complete",
  extra: Partial<Message> = {},
): Message {
  return {
    id,
    conversation_id: "c",
    parent_message_id: null,
    role,
    status,
    content: role === "user" ? `question ${id}` : "",
    metadata: {},
    created_at: "2026-09-15T10:00:00Z",
    ...extra,
  };
}

describe("turnStatusCopy", () => {
  it("maps failed turns by error code with a generic fallback", () => {
    expect(
      turnStatusCopy({ status: "failed", error_code: "EXECUTION_TIMEOUT" }),
    ).toMatchObject({ tone: "error", title: "This answer failed" });
    expect(
      turnStatusCopy({ status: "failed", error_code: "UNKNOWN" })?.message,
    ).toMatch(/Something went wrong/u);
  });

  it("marks cancelled and streaming rows, and leaves complete ones alone", () => {
    expect(turnStatusCopy({ status: "cancelled" })?.title).toBe("Stopped");
    expect(turnStatusCopy({ status: "streaming" })?.title).toBe(
      "Still working",
    );
    expect(turnStatusCopy({ status: "complete" })).toBeNull();
  });
});

describe("retryableTurn", () => {
  it("offers retry only on the newest assistant row when it failed", () => {
    const messages = [
      message("u1", "user"),
      message("a1", "assistant", "failed", { parent_message_id: "u1" }),
      message("u2", "user"),
      message("a2", "assistant", "failed", { parent_message_id: "u2" }),
    ];
    expect(retryableTurn(messages)?.assistant.id).toBe("a2");
    expect(retryableTurn(messages)?.user.id).toBe("u2");
  });

  it("does not retry an older failure once a later turn completed", () => {
    expect(
      retryableTurn([
        message("u1", "user"),
        message("a1", "assistant", "failed"),
        message("u2", "user"),
        message("a2", "assistant", "complete"),
      ]),
    ).toBeNull();
  });

  it("falls back to the preceding user message without a parent id", () => {
    expect(
      retryableTurn([
        message("u1", "user"),
        message("a1", "assistant", "failed"),
      ])?.user.id,
    ).toBe("u1");
  });
});
