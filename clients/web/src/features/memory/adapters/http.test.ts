import { afterEach, describe, expect, it, vi } from "vitest";

import type {
  CreateMemoryBody,
  MemoryItem,
  UpdateMemoryBody,
} from "@/types/api";

function item(id: string, content: string, kind: MemoryItem["kind"] = "fact"): MemoryItem {
  return {
    id,
    kind,
    content,
    status: "active",
    confidence: 1,
    last_used_at: "2026-09-15T10:00:00Z",
    created_at: "2026-09-15T09:00:00Z",
  };
}

const api = vi.hoisted(() => ({
  createMemory: vi.fn(),
  updateMemory: vi.fn(),
  deleteAllMemories: vi.fn(),
  updateMemorySettings: vi.fn(),
}));

vi.mock("@/features/memory/api", () => ({
  ...api,
  getMemory: vi.fn(),
  deleteMemory: vi.fn(),
  getMemorySettings: vi.fn(),
  listMemories: vi.fn(),
}));

api.createMemory.mockImplementation(async (body: CreateMemoryBody) =>
  item("mem_new", body.content, body.kind),
);
api.updateMemory.mockImplementation(async (id: string, body: UpdateMemoryBody) =>
  item(id, body.content ?? "unchanged", body.kind ?? "fact"),
);

const { httpMemoryRepository } = await import("@/features/memory/adapters/http");

afterEach(() => {
  api.createMemory.mockClear();
  api.updateMemory.mockClear();
  api.deleteAllMemories.mockClear();
  api.updateMemorySettings.mockClear();
});

describe("http memory repository", () => {
  it("creates a memory as one line, as a fact by default", async () => {
    const record = await httpMemoryRepository.create({
      title: "",
      content: "  Prefers   Hindi\nsummaries ",
    });

    expect(api.createMemory).toHaveBeenCalledWith({
      content: "Prefers Hindi summaries",
      kind: "fact",
    });
    expect(record.title).toBe("Prefers Hindi summaries");
    expect(record.content).toBe("");
  });

  it("sends a kind the server accepts and never the old 'note'", async () => {
    await httpMemoryRepository.create({ title: "", content: "x", kind: "preference" });
    await httpMemoryRepository.create({ title: "", content: "y", kind: "note" });

    expect(api.createMemory.mock.calls.map(([body]) => body.kind)).toEqual([
      "preference",
      "fact",
    ]);
  });

  it("joins a leftover title into the one line", async () => {
    await httpMemoryRepository.create({ title: "Style", content: "Cite articles." });

    expect(api.createMemory).toHaveBeenCalledWith({
      content: "Style Cite articles.",
      kind: "fact",
    });
  });

  it("edits with PATCH, sending only what changed", async () => {
    await httpMemoryRepository.update("mem_1", { kind: "profile" });
    await httpMemoryRepository.update("mem_1", { title: "", content: "New text" });

    expect(api.updateMemory.mock.calls).toEqual([
      ["mem_1", { kind: "profile" }],
      ["mem_1", { content: "New text" }],
    ]);
  });

  it("clears all memory with one DELETE and leaves the setting alone", async () => {
    await httpMemoryRepository.clearAll();

    expect(api.deleteAllMemories).toHaveBeenCalledTimes(1);
    expect(api.updateMemorySettings).not.toHaveBeenCalled();
  });
});
