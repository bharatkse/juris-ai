"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, MessageSquareOff, RefreshCw } from "lucide-react";

import { Composer } from "@/features/chat/components/composer";
import { ConversationHeader } from "@/features/chat/components/conversation-header";
import { MessageList } from "@/features/chat/components/message-list";
import { ChatErrorBanner } from "@/features/chat/components/quota-banner";
import { logChatError } from "@/features/chat/error-copy";
import { PAGE_GUTTER } from "@/components/layout/page-container";
import { SidePanel } from "@/components/layout/side-panel";
import { CitationDrawer } from "@/features/citations/components/citation-drawer";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { LegalDisclaimer } from "@/components/legal-disclaimer";
import type { ApprovalStep } from "@/features/approvals/api";
import { approvalErrorText } from "@/features/approvals/logic";
import {
  useApprovalDecision,
  useApprovalResume,
} from "@/features/approvals/queries";
import { takeFirstMessage } from "@/features/chat/first-message";
import { useSendMessage, type SendMessageInput } from "@/features/chat/queries";
import {
  flattenConversationMessages,
  mergeConversationMessages,
  useConversation,
  useConversationAnswerDetails,
  useConversationApprovalStates,
  useConversationHistory,
} from "@/features/conversations/queries";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { COPY } from "@/constants/copy";
import { ApiError } from "@/lib/api/errors";
import type { ApprovalDecision, Citation, Message, Source } from "@/types/api";
import { cn } from "@/lib/utils";

function ConversationLoading() {
  return (
    <div
      className="flex h-full min-h-0 flex-col overflow-hidden"
      aria-busy="true"
      aria-label="Loading conversation"
    >
      <div
        data-page-gutter=""
        className={cn("min-h-0 flex-1 overflow-hidden", PAGE_GUTTER)}
      >
        <div className="mx-auto w-full max-w-chat space-y-7 py-6">
          <div className="flex justify-end">
            <Skeleton className="h-20 w-2/3 max-w-lg" />
          </div>
          <Skeleton className="h-44 w-5/6 max-w-2xl" />
          <div className="flex justify-end">
            <Skeleton className="h-16 w-1/2 max-w-md" />
          </div>
        </div>
      </div>
      <div
        data-page-gutter=""
        className={cn(
          "shrink-0 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2",
          PAGE_GUTTER,
        )}
      >
        <div className="mx-auto w-full max-w-chat">
          <Skeleton className="h-28 rounded-xl" />
          <LegalDisclaimer className="mx-auto mt-2 max-w-xl justify-center text-center" />
        </div>
      </div>
    </div>
  );
}

function ConversationError({
  notFound,
  onRetry,
}: {
  notFound: boolean;
  onRetry: () => void;
}) {
  return (
    <div className="flex min-h-full items-center justify-center px-5 py-12">
      <div className="max-w-md text-center">
        <span className="mx-auto grid size-12 place-items-center rounded-full border border-border bg-surface">
          <MessageSquareOff
            className={cn(ICON_SIZES.empty, "text-primary")}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
        </span>
        <h1 className="mt-5 text-h1 font-semibold">
          {notFound ? "Conversation not found" : "Could not load conversation"}
        </h1>
        <p className="mt-2 text-body leading-6 text-muted-foreground">
          {notFound
            ? "This conversation was archived or does not exist."
            : "The conversation could not be loaded. Check your connection and try again."}
        </p>
        <div className="mt-6 flex justify-center gap-3">
          <Link href="/app" className={buttonVariants({ variant: "outline" })}>
            <ArrowLeft
              className={ICON_SIZES.inline}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            Workspace
          </Link>
          {!notFound ? (
            <Button type="button" onClick={onRetry}>
              <RefreshCw
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              Retry
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** Sends the message typed on /app once this conversation has loaded. */
function FirstMessageSender({
  conversationId,
  onSend,
}: {
  conversationId: string;
  onSend: (input: SendMessageInput) => Promise<boolean>;
}) {
  useEffect(() => {
    // takeFirstMessage returns it once, so re-runs (new onSend, StrictMode) are no-ops.
    const first = takeFirstMessage(conversationId);
    if (first) {
      void onSend(first).catch(() => {
        // The send error banner renders the failure and offers Retry.
      });
    }
  }, [conversationId, onSend]);
  return null;
}

interface CitationPanelState {
  messageId: string;
  citations: Citation[];
  sources: Source[];
  selectedIndex: number;
}

export function ConversationView({
  conversationId,
  initialPrompt,
  expectsFile,
}: {
  conversationId: string;
  initialPrompt?: string;
  expectsFile?: boolean;
}) {
  const router = useRouter();
  const conversation = useConversation(conversationId);
  const history = useConversationHistory(conversationId);
  const answerDetails = useConversationAnswerDetails(conversationId);
  const approvalStates = useConversationApprovalStates(conversationId);
  const send = useSendMessage(conversationId);
  const approvalDecision = useApprovalDecision(conversationId);
  const approvalResume = useApprovalResume(conversationId);
  useEffect(() => {
    if (approvalDecision.error) logChatError("approval decision failed", approvalDecision.error);
  }, [approvalDecision.error]);
  useEffect(() => {
    if (approvalResume.error) logChatError("approval retry failed", approvalResume.error);
  }, [approvalResume.error]);
  const [userFiles, setUserFiles] = useState<Record<string, File[]>>({});
  const [recentMessages, setRecentMessages] = useState<Message[]>([]);
  const [citationPanel, setCitationPanel] = useState<CitationPanelState | null>(
    null,
  );
  const [retryBlocked, setRetryBlocked] = useState(false);
  const [composerResetVersion, setComposerResetVersion] = useState(0);
  const [cancelledNotice, setCancelledNotice] = useState<string | null>(null);
  const openCitations = useCallback(
    (
      messageId: string,
      citations: Citation[],
      sources: Source[],
      index: number,
    ) => {
      setCitationPanel({
        messageId,
        citations,
        sources,
        selectedIndex: index,
      });
    },
    [],
  );
  const closeCitations = useCallback(() => setCitationPanel(null), []);

  if (conversation.isPending || history.isPending) {
    return <ConversationLoading />;
  }

  const queryError =
    (!conversation.data ? conversation.error : null) ??
    (!history.data ? history.error : null);
  if (queryError) {
    const notFound =
      queryError instanceof ApiError && queryError.httpStatus === 404;
    return (
      <ConversationError
        notFound={notFound}
        onRetry={() => {
          void conversation.refetch();
          void history.refetch();
        }}
      />
    );
  }

  const messages = mergeConversationMessages(
    flattenConversationMessages(history.data),
    recentMessages,
  );
  const pending = send.isPending
    ? {
        content: send.variables.message,
        files: send.variables.files,
      }
    : undefined;
  // Of the last decision or retry made here; the card of its approval shows it.
  const approvalRequest =
    approvalResume.submittedAt > approvalDecision.submittedAt
      ? approvalResume
      : approvalDecision;
  const approvalError = !approvalRequest.variables
    ? null
    : approvalRequest.error
      ? {
          approvalId: approvalRequest.variables.approvalId,
          message: approvalErrorText(approvalRequest.error),
        }
      : approvalRequest === approvalResume &&
          approvalResume.variables?.step.kind === "retry" &&
          approvalResume.data?.can_retry
        ? {
            approvalId: approvalRequest.variables.approvalId,
            message: COPY.approvalRetryFailed,
          }
        : null;

  async function sendMessage(input: SendMessageInput): Promise<boolean> {
    setCancelledNotice(null);
    const result = await send.mutateAsync(input);
    if (result.kind === "cancelled") {
      setCancelledNotice(
        "Generation stopped. Your message and attachments are ready to resend.",
      );
      return false;
    }

    const now = Date.now();
    const userMessage =
      result.kind === "sync"
        ? result.response.user_message
        : {
            id: result.complete.metadata.user_message_id,
            conversation_id: result.complete.metadata.conversation_id,
            parent_message_id: null,
            role: "user" as const,
            status: "complete" as const,
            content: input.message,
            metadata: {
              attachments: input.files.map((file) => ({
                name: file.name,
                size: file.size,
                type: file.type,
              })),
            },
            created_at: new Date(now).toISOString(),
          };
    const assistantMessage =
      result.kind === "sync"
        ? result.response.assistant_message
        : {
            id: result.complete.metadata.assistant_message_id,
            conversation_id: result.complete.metadata.conversation_id,
            parent_message_id: result.complete.metadata.user_message_id,
            role: "assistant" as const,
            status:
              result.complete.metadata.response_metadata.completeness ===
              "incomplete"
                ? ("incomplete" as const)
                : ("complete" as const),
            content: result.complete.content,
            metadata: {
              ...result.complete.metadata.response_metadata,
              approval:
                result.complete.metadata.approval,
              citations: result.complete.metadata.citations,
              sources: result.complete.metadata.sources,
              usage: result.complete.metadata.usage,
            },
            created_at: new Date(now + 1).toISOString(),
          };

    setRecentMessages((current) =>
      mergeConversationMessages(current, [userMessage, assistantMessage]),
    );
    if (input.files.length) {
      setUserFiles((current) => ({
        ...current,
        [userMessage.id]: input.files,
      }));
    }
    setComposerResetVersion((current) => current + 1);
    router.replace(`/app/c/${encodeURIComponent(conversationId)}`, {
      scroll: false,
    });
    return true;
  }

  async function decide(
    approvalId: string,
    decision: ApprovalDecision,
    options?: {
      reason?: string;
      editedPayload?: Record<string, unknown>;
      draftFingerprint?: string;
    },
  ) {
    try {
      await approvalDecision.mutateAsync({
        approvalId,
        decision,
        decisionReason: options?.reason,
        editedPayload: options?.editedPayload,
        draftFingerprint: options?.draftFingerprint,
      });
      void history.refetch();
    } catch {
      // The inline approval card renders the normalized mutation error.
    }
  }

  async function resumeApproval(approvalId: string, step: ApprovalStep) {
    try {
      await approvalResume.mutateAsync({ approvalId, step });
      void history.refetch();
    } catch {
      // Card shows the mutation error via approvalError when ids match.
    }
  }

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <ConversationHeader conversationId={conversationId} />
        <MessageList
          messages={messages}
          pending={pending}
          streamProgress={send.streamProgress}
          answerDetails={answerDetails.data}
          approvalStates={approvalStates.data}
          approvalPendingId={
            approvalDecision.isPending
              ? approvalDecision.variables.approvalId
              : approvalResume.isPending
                ? approvalResume.variables.approvalId
                : undefined
          }
          approvalError={approvalError}
          selectedCitation={
            citationPanel
              ? {
                  messageId: citationPanel.messageId,
                  index: citationPanel.selectedIndex,
                }
              : undefined
          }
          userFiles={userFiles}
          hasMore={history.hasNextPage}
          loadingMore={history.isFetchingNextPage}
          onLoadMore={() => history.fetchNextPage()}
          onOpenCitations={openCitations}
          onApprovalDecision={decide}
          onApprovalResume={resumeApproval}
          retryDisabled={send.isPending || retryBlocked}
          onRetryTurn={(userMessage, files) => {
            if (send.isPending) return;
            void sendMessage({ message: userMessage.content, files }).catch(
              () => {
                // The send error banner renders the failure.
              },
            );
          }}
        />
        {/* A usage limit with its reset time shows as the composer's lock. */}
        {send.error instanceof ApiError &&
        !send.isPending &&
        send.error.usageLimit === undefined ? (
          <div
            data-page-gutter=""
            className={cn("shrink-0 bg-background pt-2", PAGE_GUTTER)}
          >
            <div className="mx-auto max-w-chat">
              <ChatErrorBanner
                error={send.error}
                retrying={send.isPending}
                onBlockedChange={setRetryBlocked}
                onRetry={() => {
                  if (send.variables) void sendMessage(send.variables);
                }}
              />
            </div>
          </div>
        ) : null}
        <FirstMessageSender
          conversationId={conversationId}
          onSend={sendMessage}
        />
        <Composer
          initialPrompt={initialPrompt}
          expectsFile={expectsFile}
          sending={send.isPending}
          sendBlocked={retryBlocked}
          resetVersion={composerResetVersion}
          statusMessage={cancelledNotice}
          onSend={sendMessage}
          onStop={send.stop}
        />
      </div>
      <SidePanel
        open={Boolean(citationPanel)}
        title="Sources"
        onClose={closeCitations}
      >
        {citationPanel ? (
          <CitationDrawer
            citations={citationPanel.citations}
            sources={citationPanel.sources}
            selectedIndex={citationPanel.selectedIndex}
            onSelect={(selectedIndex) =>
              setCitationPanel((current) =>
                current ? { ...current, selectedIndex } : current,
              )
            }
            onClose={closeCitations}
            embedded
          />
        ) : null}
      </SidePanel>
    </div>
  );
}
