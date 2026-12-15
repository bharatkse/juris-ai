import { apiFetch } from "@/lib/api/client";
import { normalizeMessage } from "@/features/conversations/api";
import type { ChatResponse, ChatResponseBody } from "@/types/api";

export interface SendChatInput {
  conversationId: string;
  message: string;
  files: File[];
}

export function buildChatFormData(input: SendChatInput): FormData {
  const form = new FormData();
  form.append("conversation_id", input.conversationId);
  form.append("message", input.message);

  for (const file of input.files) {
    form.append("files", file);
  }

  return form;
}


export async function sendChat(input: SendChatInput): Promise<ChatResponse> {
  const body = await apiFetch<ChatResponseBody>("/api/backend/chat", {
    method: "POST",
    body: buildChatFormData(input),
  });

  return {
    conversation_id: body.conversation_id,
    response: body.response,
    usage_warning: body.usage_warning,
    user_message: normalizeMessage(body.user_message),
    assistant_message: normalizeMessage(body.assistant_message),
  };
}
