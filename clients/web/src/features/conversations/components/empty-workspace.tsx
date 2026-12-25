"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";

import { PAGE_GUTTER } from "@/components/layout/page-container";
import { Button } from "@/components/ui/button";
import { Composer } from "@/features/chat/components/composer";
import { handOffFirstMessage } from "@/features/chat/first-message";
import type { SendMessageInput } from "@/features/chat/queries";
import {
  STARTER_PROMPTS,
  starterConversationTitle,
} from "@/features/chat/starters";
import { useCreateConversation } from "@/features/conversations/queries";
import { cn } from "@/lib/utils";

export function EmptyWorkspace() {
  const router = useRouter();
  const createConversation = useCreateConversation();
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function startConversation({
    prompt,
    title,
    expectsFile = false,
    send,
  }: {
    prompt?: string;
    title?: string;
    expectsFile?: boolean;
    /** Sent on the new conversation page (a typed message); a prompt only pre-fills. */
    send?: SendMessageInput;
  }) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    try {
      const conversation = await createConversation.mutateAsync(title);
      if (send) handOffFirstMessage(conversation.id, send);
      const params = new URLSearchParams();
      if (prompt) params.set("prompt", prompt);
      if (expectsFile) params.set("expectsFile", "1");
      const query = params.size ? `?${params.toString()}` : "";
      router.replace(`/app/c/${encodeURIComponent(conversation.id)}${query}`);
    } catch (error) {
      inFlight.current = false;
      setBusy(false);
      toast.error(
        error instanceof Error ? error.message : "Could not create conversation.",
      );
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div
        data-page-gutter=""
        className={cn(
          "flex min-h-0 flex-1 flex-col items-center justify-center",
          PAGE_GUTTER,
        )}
      >
        <div className="w-full max-w-chat text-center">
          <h1 className="font-serif text-display-lg font-medium text-foreground sm:text-hero-sm">
            What do you want to work on?
          </h1>
          <p className="mx-auto mt-3 max-w-md text-body leading-6 text-muted-foreground">
            Answers are legal information, not advice. Name a jurisdiction when
            it matters.
          </p>
          <div className="mt-8 flex flex-wrap justify-center gap-2">
            {STARTER_PROMPTS.map((starter) => (
              <Button
                type="button"
                key={starter.id}
                variant="outline"
                size="sm"
                className="rounded-full font-normal"
                disabled={createConversation.isPending || busy}
                onClick={() =>
                  startConversation({
                    prompt: starter.prompt,
                    title: starterConversationTitle(starter),
                    expectsFile: starter.expectsFile,
                  })
                }
              >
                {starter.title}
              </Button>
            ))}
          </div>
        </div>
      </div>
      <Composer
        sending={createConversation.isPending || busy}
        centered
        onSend={async ({ message, files }) => {
          await startConversation({
            title: message.slice(0, 80),
            send: { message, files },
          });
          return false;
        }}
      />
    </div>
  );
}
