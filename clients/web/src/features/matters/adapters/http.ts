import type {
  Matter,
  MatterDraft,
  MatterRepository,
} from "@/features/matters/types";
import { apiFetch, jsonRequest } from "@/lib/api/client";

const ENDPOINT = "/api/backend/projects";

export const httpMatterRepository: MatterRepository = {
  persistence: "http",

  list() {
    return apiFetch<Matter[]>(ENDPOINT);
  },

  get(id) {
    return apiFetch<Matter>(`${ENDPOINT}/${encodeURIComponent(id)}`);
  },

  create(draft: MatterDraft) {
    return apiFetch<Matter>(ENDPOINT, jsonRequest(draft, { method: "POST" }));
  },

  update(id, draft) {
    return apiFetch<Matter>(
      `${ENDPOINT}/${encodeURIComponent(id)}`,
      jsonRequest(draft, { method: "PATCH" }),
    );
  },

  delete(id) {
    return apiFetch<void>(`${ENDPOINT}/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },

  addConversation(matterId, conversationId) {
    return apiFetch<Matter>(
      `${ENDPOINT}/${encodeURIComponent(matterId)}/conversations`,
      jsonRequest({ conversation_id: conversationId }, { method: "POST" }),
    );
  },

  removeConversation(matterId, conversationId) {
    return apiFetch<Matter>(
      `${ENDPOINT}/${encodeURIComponent(matterId)}/conversations/${encodeURIComponent(conversationId)}`,
      { method: "DELETE" },
    );
  },

  addDocument(matterId, documentId) {
    return apiFetch<Matter>(
      `${ENDPOINT}/${encodeURIComponent(matterId)}/documents`,
      jsonRequest({ document_id: documentId }, { method: "POST" }),
    );
  },

  removeDocument(matterId, documentId) {
    return apiFetch<Matter>(
      `${ENDPOINT}/${encodeURIComponent(matterId)}/documents/${encodeURIComponent(documentId)}`,
      { method: "DELETE" },
    );
  },
};
