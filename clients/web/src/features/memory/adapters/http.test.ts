import { afterEach, describe, expect, it, vi } from "vitest";

import type { MemoryItem } from "@/types/api";

const stored: { content: string } = { content: "" };

vi.mock("@/features/memory/api", () => ({
  getMemory: vi.fn(async (id: string) => item(id, stored.content)),
  deleteMemory: vi.fn(),
  getMemorySettings: vi.fn(),
  listMemories: vi.fn(),
  updateMemorySettings: vi.fn(),
}));

const apiFetch = vi.fn(async (_url: string, init?: RequestInit) => {
  stored.content = (JSON.parse(String(init?.body)) as { content: string }).content;
  return item("mem_1", stored.content);
});

vi.mock("@/lib/api/client", () => ({
  apiFetch: (url: string, init?: RequestInit) => apiFetch(url, init),
  jsonRequest: (body: unknown, init: RequestInit) => ({
    ...init,
    body: JSON.stringify(body),
  }),
}));

function item(id: string, content: string): MemoryItem {
  return {
    id,
    kind: "note",
    content,
    status: "active",
    confidence: 1,
    last_used_at: "2026-09-15T10:00:00Z",
    created_at: "2026-09-15T09:00:00Z",
  };
}

const { httpMemoryRepository } = await import("@/features/memory/adapters/http");

afterEach(() => apiFetch.mockClear());

describe("http memory repository", () => {
  it("saves an edit of a one-line memory without repeating its title", async () => {
    stored.content = "Prefers Indian Constitution citations";
    const record = await httpMemoryRepository.get("mem_1");

    const saved = await httpMemoryRepository.update("mem_1", {
      title: record.title,
      content: record.content,
    });

    expect(stored.content).toBe("Prefers Indian Constitution citations");
    expect(saved.title).toBe("Prefers Indian Constitution citations");
    expect(saved.content).toBe("");
  });

  it("round-trips a titled memory unchanged", async () => {
    stored.content = "Style\n\nCite articles.";
    const record = await httpMemoryRepository.get("mem_1");

    await httpMemoryRepository.update("mem_1", {
      title: record.title,
      content: record.content,
    });

    expect(stored.content).toBe("Style\n\nCite articles.");
  });

  it("creates a title-only memory as one line", async () => {
    await httpMemoryRepository.create({ title: "Prefers Hindi", content: "" });
    expect(stored.content).toBe("Prefers Hindi");
  });
});
