import { describe, expect, it } from "vitest";

import {
  filterConversations,
  flattenConversationMessages,
  flattenConversations,
  formatRelativeTime,
  mergeConversationMessages,
} from "@/features/conversations/queries";
import {
  buildConversationListUrl,
  normalizeMessage,
} from "@/features/conversations/api";
import type { Conversation, Message, Paginated } from "@/types/api";

const conversation: Conversation = {
  id: "conv_1",
  user_id: "user_1",
  title: "Article 21 research",
  is_active: true,
  memory_disabled: false,
  created_at: "2026-09-15T10:00:00Z",
  updated_at: "2026-09-15T10:00:00Z",
};

describe("conversation API helpers", () => {
  it("builds a stable paginated URL", () => {
    expect(buildConversationListUrl(20, 10)).toBe(
      "/api/backend/conversations?offset=20&limit=10",
    );
  });

  it("keeps status and error_code and fills omitted null fields", () => {
    const message = normalizeMessage({
      id: "msg_1",
      conversation_id: "conv_1",
      role: "assistant",
      status: "failed",
      error_code: "EXECUTION_TIMEOUT",
      content: "",
      metadata: {},
      citations: [],
      sources: [],
      created_at: "2026-09-15T10:00:00Z",
    });

    expect(message.status).toBe("failed");
    expect(message.error_code).toBe("EXECUTION_TIMEOUT");
    expect(message.parent_message_id).toBeNull();
    expect(message.metadata).toEqual({});
  });

  it("copies top-level message citations onto metadata", () => {
    const message = normalizeMessage({
      id: "msg_2",
      conversation_id: "conv_1",
      parent_message_id: "msg_1",
      role: "assistant",
      status: "complete",
      content: "Answer",
      metadata: { agents: ["legal"] },
      citations: [{ title: "Art. 21", source: "Constitution" }],
      sources: [{ title: "Constitution" }],
      created_at: "2026-09-15T10:00:00Z",
    });
    expect(message.metadata.citations).toEqual([
      { title: "Art. 21", source: "Constitution" },
    ]);
    expect(message.metadata.sources).toEqual([{ title: "Constitution" }]);
  });
});

describe("conversation query helpers", () => {
  it("flattens and filters loaded conversation pages", () => {
    const data = {
      pages: [
        {
          items: [conversation],
          pagination: { offset: 0, limit: 20, total: 1, has_more: false },
        },
      ] satisfies Paginated<Conversation>[],
      pageParams: [0],
    };

    expect(flattenConversations(data)).toEqual([conversation]);
    expect(filterConversations([conversation], "article 21")).toEqual([
      conversation,
    ]);
    expect(filterConversations([conversation], "contract")).toEqual([]);
  });

  it("sorts message pages chronologically", () => {
    const event = (id: string, created_at: string): Message => ({
      id,
      conversation_id: "conv_1",
      parent_message_id: null,
      role: "user",
      status: "complete",
      content: id,
      metadata: {},
      created_at,
    });
    const data = {
      pages: [
        {
          items: [
            event("later", "2026-09-15T10:01:00Z"),
            event("earlier", "2026-09-15T10:00:00Z"),
          ],
          pagination: { offset: 0, limit: 100, total: 2, has_more: false },
        },
      ] satisfies Paginated<Message>[],
      pageParams: [0],
    };

    expect(flattenConversationMessages(data).map(({ id }) => id)).toEqual([
      "earlier",
      "later",
    ]);
    expect(
      mergeConversationMessages(flattenConversationMessages(data), [
        event("newest", "2026-09-15T10:02:00Z"),
        event("later", "2026-09-15T10:01:00Z"),
      ]).map(({ id }) => id),
    ).toEqual(["earlier", "later", "newest"]);
  });

  it("formats concise relative timestamps", () => {
    const now = new Date("2026-09-15T10:00:00Z").getTime();
    expect(formatRelativeTime("2026-09-15T09:58:00Z", now)).toBe("2m");
    expect(formatRelativeTime("2026-09-14T10:00:00Z", now)).toBe("1d");
  });
});
