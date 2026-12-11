import { apiFetch, jsonRequest } from "@/lib/api/client";
import type {
  CreateMemoryBody,
  MemoryItem,
  MemorySettings,
  Paginated,
  UpdateMemoryBody,
} from "@/types/api";

const MEMORY_ENDPOINT = "/api/backend/memory";

export async function getMemorySettings(
  signal?: AbortSignal,
): Promise<MemorySettings> {
  return apiFetch<MemorySettings>(`${MEMORY_ENDPOINT}/settings`, { signal });
}

export async function updateMemorySettings(
  enabled: boolean,
): Promise<MemorySettings> {
  return apiFetch<MemorySettings>(
    `${MEMORY_ENDPOINT}/settings`,
    jsonRequest({ enabled }, { method: "PUT" }),
  );
}

export async function listMemories(
  offset = 0,
  limit = 20,
  signal?: AbortSignal,
): Promise<Paginated<MemoryItem>> {
  const params = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  return apiFetch<Paginated<MemoryItem>>(
    `${MEMORY_ENDPOINT}/items?${params.toString()}`,
    { signal },
  );
}

export async function getMemory(
  id: string,
  signal?: AbortSignal,
): Promise<MemoryItem> {
  return apiFetch<MemoryItem>(
    `${MEMORY_ENDPOINT}/items/${encodeURIComponent(id)}`,
    { signal },
  );
}

export async function deleteMemory(id: string): Promise<void> {
  return apiFetch<void>(
    `${MEMORY_ENDPOINT}/items/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );
}

/** 201 for a new memory; 200 with the existing one for text you already had. */
export async function createMemory(
  body: CreateMemoryBody,
): Promise<MemoryItem> {
  return apiFetch<MemoryItem>(
    `${MEMORY_ENDPOINT}/items`,
    jsonRequest(body, { method: "POST" }),
  );
}

export async function updateMemory(
  id: string,
  body: UpdateMemoryBody,
): Promise<MemoryItem> {
  return apiFetch<MemoryItem>(
    `${MEMORY_ENDPOINT}/items/${encodeURIComponent(id)}`,
    jsonRequest(body, { method: "PATCH" }),
  );
}

/** Deletes every saved memory; the memory setting is left as it is. */
export async function deleteAllMemories(): Promise<void> {
  return apiFetch<void>(`${MEMORY_ENDPOINT}/items`, { method: "DELETE" });
}
