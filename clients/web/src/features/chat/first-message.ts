import type { SendMessageInput } from "@/features/chat/queries";

// A message typed on /app is sent once its new conversation page has loaded.
// It is kept in memory, not in the URL, so a reload or a shared link never
// sends it again, and attached files survive the client-side navigation.
const pending = new Map<string, SendMessageInput>();

export function handOffFirstMessage(
  conversationId: string,
  input: SendMessageInput,
) {
  pending.set(conversationId, input);
}

/** Returns the handed-off message once, then forgets it. */
export function takeFirstMessage(
  conversationId: string,
): SendMessageInput | undefined {
  const input = pending.get(conversationId);
  pending.delete(conversationId);
  return input;
}
