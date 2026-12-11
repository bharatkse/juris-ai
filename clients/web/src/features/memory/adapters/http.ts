import {
  createMemory,
  deleteAllMemories,
  deleteMemory,
  getMemory,
  getMemorySettings,
  listMemories,
  updateMemory,
  updateMemorySettings,
} from "@/features/memory/api";
import {
  filterAndSortMemories,
  MEMORY_KINDS,
  memoryItemToRecord,
  normalizeMemoryText,
  type MemoryDraft,
  type MemoryRecord,
  type MemoryRepository,
} from "@/features/memory/types";
import type { MemoryKind, UpdateMemoryBody } from "@/types/api";

async function loadAll(signal?: AbortSignal): Promise<MemoryRecord[]> {
  const records: MemoryRecord[] = [];
  let offset = 0;
  const limit = 50;
  for (;;) {
    const page = await listMemories(offset, limit, signal);
    records.push(...page.items.map(memoryItemToRecord));
    if (!page.pagination.has_more) break;
    offset += page.pagination.limit;
  }
  return records;
}

export const httpMemoryRepository: MemoryRepository = {
  persistence: "http",

  getSettings(signal) {
    return getMemorySettings(signal);
  },

  setEnabled(enabled) {
    return updateMemorySettings(enabled);
  },

  async list(query, signal) {
    return filterAndSortMemories(await loadAll(signal), query);
  },

  async get(id, signal) {
    const item = await getMemory(id, signal);
    return memoryItemToRecord(item);
  },

  async create(draft: MemoryDraft): Promise<MemoryRecord> {
    const item = await createMemory({
      content: draftText(draft),
      kind: memoryKind(draft.kind) ?? "fact",
    });
    return memoryItemToRecord(item);
  },

  async update(id, draft): Promise<MemoryRecord> {
    const body: UpdateMemoryBody = {};
    if (draft.title !== undefined || draft.content !== undefined) {
      body.content = draftText(draft);
    }
    const kind = memoryKind(draft.kind);
    if (kind) body.kind = kind;
    const item = await updateMemory(id, body);
    return memoryItemToRecord(item);
  },

  delete(id) {
    return deleteMemory(id);
  },

  clearAll() {
    return deleteAllMemories();
  },
};

/**
 * The server stores one line (whitespace collapsed), so the http editor has a
 * single field. A draft that still carries a title is joined into that line.
 */
function draftText(draft: Partial<MemoryDraft>): string {
  return normalizeMemoryText(
    [draft.title ?? "", draft.content ?? ""].join(" "),
  );
}

function memoryKind(kind: string | undefined): MemoryKind | undefined {
  return MEMORY_KINDS.find((value) => value === kind);
}
