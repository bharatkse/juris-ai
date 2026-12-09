import { apiFetch, jsonRequest } from "@/lib/api/client";
import type {
  Citation,
  Conversation,
  Message,
  MessageMetadata,
  MessageStatus,
  Paginated,
  Source,
} from "@/types/api";

const CONVERSATIONS_ENDPOINT = "/api/backend/conversations";

export function buildConversationListUrl(offset = 0, limit = 20): string {
  const params = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  return `${CONVERSATIONS_ENDPOINT}?${params.toString()}`;
}

/** A message as the API returns it; null fields are omitted. */
export interface MessageResponse {
  id: string;
  conversation_id: string;
  parent_message_id?: string | null;
  role: Message["role"];
  status: MessageStatus;
  error_code?: string | null;
  content: string;
  metadata?: MessageMetadata;
  citations?: Citation[];
  sources?: Source[];
  created_at: string;
}

export function normalizeMessage(response: MessageResponse): Message {
  const metadata: MessageMetadata = { ...(response.metadata ?? {}) };
  if (response.citations?.length) {
    metadata.citations = response.citations;
  }
  if (response.sources?.length) {
    metadata.sources = response.sources;
  }

  return {
    id: response.id,
    conversation_id: response.conversation_id,
    parent_message_id: response.parent_message_id ?? null,
    role: response.role,
    status: response.status,
    error_code: response.error_code ?? null,
    content: response.content,
    metadata,
    created_at: response.created_at,
  };
}

export async function listConversations(
  offset = 0,
  limit = 20,
  signal?: AbortSignal,
): Promise<Paginated<Conversation>> {
  return apiFetch<Paginated<Conversation>>(
    buildConversationListUrl(offset, limit),
    { signal },
  );
}

export async function createConversation(
  title?: string,
): Promise<Conversation> {
  return apiFetch<Conversation>(
    CONVERSATIONS_ENDPOINT,
    jsonRequest(title ? { title } : {}, { method: "POST" }),
  );
}

export async function getConversation(
  id: string,
  signal?: AbortSignal,
): Promise<Conversation> {
  return apiFetch<Conversation>(
    `${CONVERSATIONS_ENDPOINT}/${encodeURIComponent(id)}`,
    { signal },
  );
}

export async function setConversationMemoryDisabled(
  id: string,
  memoryDisabled: boolean,
): Promise<Conversation> {
  return apiFetch<Conversation>(
    `${CONVERSATIONS_ENDPOINT}/${encodeURIComponent(id)}/memory`,
    jsonRequest({ memory_disabled: memoryDisabled }, { method: "PUT" }),
  );
}

export async function archiveConversation(id: string): Promise<void> {
  return apiFetch<void>(`${CONVERSATIONS_ENDPOINT}/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function listConversationMessages(
  id: string,
  offset = 0,
  limit = 100,
  signal?: AbortSignal,
): Promise<Paginated<Message>> {
  const params = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  const page = await apiFetch<Paginated<MessageResponse>>(
    `${CONVERSATIONS_ENDPOINT}/${encodeURIComponent(id)}/messages?${params.toString()}`,
    { signal },
  );

  return {
    ...page,
    items: page.items.map(normalizeMessage),
  };
}
