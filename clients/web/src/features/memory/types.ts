import type { MemoryItem, MemoryKind, MemorySettings } from "@/types/api";

export interface MemoryRecord {
  id: string;
  title: string;
  content: string;
  kind: string;
  status: string;
  source: string | null;
  source_conversation_id: string | null;
  created_at: string;
  updated_at: string;
  confidence: number;
}

export interface MemoryDraft {
  title: string;
  content: string;
  kind?: string;
}

/** The kinds the server accepts, in the order the editor offers them. */
export const MEMORY_KINDS: readonly MemoryKind[] = ["fact", "preference", "profile"];

export const MEMORY_KIND_LABELS: Record<MemoryKind, string> = {
  fact: "Fact",
  preference: "Preference",
  profile: "Profile",
};

/**
 * The server keeps one short fact per memory: whitespace collapsed, at most
 * this many characters after that (USER_MEMORY_MAX_CONTENT_CHARS).
 */
export const MEMORY_MAX_CONTENT_CHARS = 300;

/** The text as the server will store it: whitespace collapsed. */
export function normalizeMemoryText(text: string): string {
  return text.split(/\s+/u).filter(Boolean).join(" ");
}

export type MemorySort = "updated" | "created";

export interface MemoryListQuery {
  search?: string;
  sort?: MemorySort;
  kind?: string;
}

export interface MemoryRepository {
  readonly persistence: "http" | "local";
  getSettings(signal?: AbortSignal): Promise<MemorySettings>;
  setEnabled(enabled: boolean): Promise<MemorySettings>;
  list(query?: MemoryListQuery, signal?: AbortSignal): Promise<MemoryRecord[]>;
  get(id: string, signal?: AbortSignal): Promise<MemoryRecord>;
  create(draft: MemoryDraft): Promise<MemoryRecord>;
  update(id: string, draft: Partial<MemoryDraft>): Promise<MemoryRecord>;
  delete(id: string): Promise<void>;
  clearAll(): Promise<void>;
}

export function titleFromContent(content: string, explicit?: string): string {
  const trimmed = explicit?.trim();
  if (trimmed) return trimmed;
  const firstLine = content.trim().split(/\n/u)[0] ?? "";
  return firstLine.slice(0, 80) || "Untitled memory";
}

/**
 * The API stores one `content` string. Memories saved here keep their title
 * on the first line, then a blank line, then the body; a one-line memory
 * (most learned ones) is all title with an empty body, so the list and the
 * detail never show the same text twice and an edit round-trips unchanged.
 */
export function splitMemoryContent(content: string): {
  title: string;
  body: string;
} {
  const trimmed = content.trim();
  const newline = trimmed.indexOf("\n");
  if (newline === -1) return { title: trimmed || "Untitled memory", body: "" };
  return {
    title: trimmed.slice(0, newline).trim() || "Untitled memory",
    body: trimmed.slice(newline + 1).replace(/^\n/u, ""),
  };
}

/** The text a memory holds, title and body together (copy, export). */
export function memoryText(record: Pick<MemoryRecord, "title" | "content">) {
  return record.content ? `${record.title}\n\n${record.content}` : record.title;
}

export function memoryItemToRecord(item: MemoryItem): MemoryRecord {
  const { title, body } = splitMemoryContent(item.content);
  return {
    id: item.id,
    title,
    content: body,
    kind: item.kind,
    status: item.status,
    source: item.source_conversation_id ?? null,
    source_conversation_id: item.source_conversation_id ?? null,
    created_at: item.created_at,
    updated_at: item.last_used_at || item.created_at,
    confidence: item.confidence,
  };
}

export function filterAndSortMemories(
  items: readonly MemoryRecord[],
  query: MemoryListQuery = {},
): MemoryRecord[] {
  const search = query.search?.trim().toLocaleLowerCase() ?? "";
  const kind = query.kind?.trim();
  let next = [...items];
  if (kind) {
    next = next.filter((item) => item.kind === kind);
  }
  if (search) {
    next = next.filter(
      (item) =>
        item.title.toLocaleLowerCase().includes(search) ||
        item.content.toLocaleLowerCase().includes(search),
    );
  }
  const sort = query.sort ?? "updated";
  next.sort((left, right) => {
    const field = sort === "created" ? "created_at" : "updated_at";
    return new Date(right[field]).getTime() - new Date(left[field]).getTime();
  });
  return next;
}
