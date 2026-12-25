"use client";

import { useEffect, useState } from "react";
import { Brain } from "lucide-react";
import { toast } from "sonner";

import { PAGE_GUTTER } from "@/components/layout/page-container";
import { RowMenu } from "@/components/layout/row-menu";
import { ICONS } from "@/config/navigation";
import { PAGES } from "@/config/pages";
import {
  useConversation,
  useSetConversationMemory,
} from "@/features/conversations/queries";
import { isPinned } from "@/features/pins/order";
import { usePins, useTogglePin } from "@/features/pins/queries";
import { displayTitle, useConversationTitles } from "@/features/titles/queries";
import { useDocumentTitle } from "@/lib/use-document-title";
import { cn } from "@/lib/utils";

/**
 * The conversation's title (the page's one `<h1>`, and the document title)
 * and its actions, above the message list. Lined up with the chat column.
 */
export function ConversationHeader({
  conversationId,
}: {
  conversationId: string;
}) {
  const conversation = useConversation(conversationId);
  const titles = useConversationTitles();
  const setMemory = useSetConversationMemory();
  const pins = usePins();
  const togglePin = useTogglePin();
  const [actionsOpen, setActionsOpen] = useState(false);
  const title = conversation.data
    ? displayTitle(conversation.data.id, conversation.data.title, titles.data)
    : undefined;
  const name = title || PAGES.conversation.title;
  useDocumentTitle(name);

  useEffect(() => {
    setActionsOpen(false);
  }, [conversationId]);

  const pinTarget = { type: "conversation" as const, id: conversationId };
  const pinned = isPinned(pins.data ?? [], pinTarget);

  return (
    <header
      data-page-gutter=""
      className={cn("shrink-0 bg-background", PAGE_GUTTER)}
    >
      <div className="mx-auto flex h-12 w-full max-w-chat items-center justify-between gap-2">
        <h1 className="min-w-0 truncate text-body font-medium text-foreground">
          {name}
        </h1>
        {conversation.data ? (
          <RowMenu
            variant="toolbar"
            label={name}
            triggerLabel="Conversation actions"
            open={actionsOpen}
            onOpenChange={setActionsOpen}
            actions={[
              {
                icon: pinned ? ICONS.unpin : ICONS.pinned,
                label: pinned ? "Unpin" : "Pin",
                onClick: () => {
                  void togglePin.mutateAsync(pinTarget);
                },
              },
              {
                icon: Brain,
                label: conversation.data.memory_disabled
                  ? "Allow memory"
                  : "Don't remember this",
                onClick: () => {
                  const current = conversation.data!;
                  void setMemory
                    .mutateAsync({
                      id: current.id,
                      memoryDisabled: !current.memory_disabled,
                    })
                    .then(() =>
                      toast.success(
                        current.memory_disabled
                          ? "Memory allowed for this conversation."
                          : "New messages will not be saved to memory.",
                      ),
                    )
                    .catch((error: unknown) =>
                      toast.error(
                        error instanceof Error
                          ? error.message
                          : "Could not update conversation memory.",
                      ),
                    );
                },
              },
            ]}
          />
        ) : null}
      </div>
    </header>
  );
}
