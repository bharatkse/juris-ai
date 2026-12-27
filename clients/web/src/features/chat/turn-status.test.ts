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

  it("explains a message the input guard refused, without naming the rule", () => {
    const copy = turnStatusCopy({
      status: "failed",
      error_code: "INPUT_REJECTED",
    });
    expect(copy?.message).toMatch(/rephrase your question/u);
    expect(copy?.message).not.toMatch(/INSTRUCTION|heuristic|classifier/u);
  });

  it("marks cancelled and streaming rows, and leaves complete ones alone", () => {
    expect(turnStatusCopy({ status: "cancelled" })?.title).toBe("Stopped");
    expect(turnStatusCopy({ status: "streaming" })?.title).toBe(
      "Still working",
    );
    expect(turnStatusCopy({ status: "complete" })).toBeNull();
  });

  it("labels an answer whose text stopped early, saved or just streamed", () => {
    for (const answer of [
      { status: "incomplete" as const },
      {
        status: "complete" as const,
        metadata: { completeness: "incomplete" as const },
      },
    ]) {
      expect(turnStatusCopy(answer)).toMatchObject({
        tone: "muted",
        title: "This answer is incomplete",
      });
    }
  });

  it("only notes a list that may be short", () => {
    expect(
      turnStatusCopy({
        status: "complete",
        metadata: { completeness: "list_may_be_short" },
      })?.title,
    ).toBe("This answer may not list every item");
  });

  it("says a turn that ran out of time isn't a full answer", () => {
    const copy = turnStatusCopy({
      status: "complete",
      metadata: { termination_reason: "partial_timeout", answered: false },
    });
    expect(copy).toMatchObject({ tone: "muted", title: "Incomplete answer" });
    expect(copy?.message).toMatch(/isn't a full answer/u);
    expect(
      turnStatusCopy({
        status: "complete",
        metadata: { termination_reason: "completed", answered: true },
      }),
    ).toBeNull();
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

  it("does not offer retry for a refused message: resending would be refused again", () => {
    expect(
      retryableTurn([
        message("u1", "user"),
        message("a1", "assistant", "failed", { error_code: "INPUT_REJECTED" }),
      ]),
    ).toBeNull();
    expect(
      retryableTurn([
        message("u1", "user"),
        message("a1", "assistant", "failed", {
          error_code: "INPUT_SCREENING_UNAVAILABLE",
        }),
      ])?.assistant.id,
    ).toBe("a1");
  });

  it("with finished, also offers the newest finished answer, not a streaming one", () => {
    const done = [
      message("u1", "user"),
      message("a1", "assistant", "complete"),
    ];
    expect(retryableTurn(done)).toBeNull();
    expect(retryableTurn(done, { finished: true })?.user.id).toBe("u1");
    expect(
      retryableTurn(
        [message("u1", "user"), message("a1", "assistant", "streaming")],
        { finished: true },
      ),
    ).toBeNull();
  });
});
