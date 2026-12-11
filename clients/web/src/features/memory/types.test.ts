import { describe, expect, it } from "vitest";

import {
  memoryItemToRecord,
  memoryText,
  splitMemoryContent,
} from "@/features/memory/types";
import type { MemoryItem } from "@/types/api";

const item: Omit<MemoryItem, "content"> = {
  id: "mem_1",
  kind: "preference",
  status: "active",
  confidence: 0.9,
  last_used_at: "2026-09-15T10:00:00Z",
  created_at: "2026-09-15T09:00:00Z",
};

describe("memory content mapping", () => {
  it("treats a one-line memory as all title, with no body to repeat it", () => {
    expect(splitMemoryContent("Prefers Indian Constitution citations")).toEqual({
      title: "Prefers Indian Constitution citations",
      body: "",
    });
  });

  it("splits a titled memory into title and body", () => {
    expect(splitMemoryContent("Style\n\nCite articles.\nKeep it short.")).toEqual({
      title: "Style",
      body: "Cite articles.\nKeep it short.",
    });
  });

  it("maps an API item without repeating the title in its content", () => {
    const record = memoryItemToRecord({ ...item, content: "Prefers Hindi summaries" });
    expect(record.title).toBe("Prefers Hindi summaries");
    expect(record.content).toBe("");
    expect(memoryText(record)).toBe("Prefers Hindi summaries");
  });

  it("joins title and body back for copy", () => {
    expect(memoryText({ title: "Style", content: "Cite articles." })).toBe(
      "Style\n\nCite articles.",
    );
  });
});
