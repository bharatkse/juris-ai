"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  Check,
  CircleSlash,
  Copy,
  FileText,
  LoaderCircle,
  RefreshCw,
  TerminalSquare,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { useVirtualizer } from "@tanstack/react-virtual";

import type { ApprovalStep } from "@/features/approvals/api";
import { ApprovalCard } from "@/features/approvals/components/approval-card";
import { currentApproval } from "@/features/approvals/logic";
import { AssistantMarkdown } from "@/features/chat/components/assistant-markdown";
import {
  DRAFT_REVIEW_NOTICE,
  GENERAL_INFORMATION_BADGE,
  GENERAL_INFORMATION_TIPS,
  presentAnswer,
} from "@/features/chat/answer-basis";
import { ragAvailable, useCapabilities } from "@/features/capabilities/queries";
import { CitationChip } from "@/features/citations/components/citation-chip";
import { PAGE_GUTTER } from "@/components/layout/page-container";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/info-tip";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import type { AnswerFeedback } from "@/features/chat/feedback";
import { useAnswerFeedback } from "@/features/chat/feedback";
import { formatFileSize } from "@/features/chat/files";
import { shouldVirtualizeMessages } from "@/features/chat/virtualization";
import type { ChatStreamProgress } from "@/features/chat/stream";
import { retryableTurn, turnStatusCopy } from "@/features/chat/turn-status";
import type {
  ApprovalDecision,
  ApprovalMetadata,
  AssistantAnswerDetails,
  Citation,
  Message,
  Source,
} from "@/types/api";
import { cn } from "@/lib/utils";

export interface PendingUserMessage {
  content: string;
  files: File[];
}

const LIFECYCLE_LABELS: Record<string, string> = {
  planning: "Planning the research…",
  answering: "Working on the answer…",
  searching: "Searching the library…",
  drafting: "Drafting the answer…",
  checking: "Checking the answer…",
  reviewing: "Checking the answer…",
  revising: "Revising the answer…",
  provisional: "Checking the answer…",
  corrected: "Finishing…",
  streaming: "Writing the answer…",
};

function lifecycleLabel(progress?: ChatStreamProgress | null): string {
  if (!progress) {
    return "Researching and drafting…";
  }
  if (progress.status === "connecting") {
    return "Connecting to Juris AI…";
  }
  const known = LIFECYCLE_LABELS[progress.phase || progress.status];
  if (known) return known;
  const value = (progress.phase || progress.status).replaceAll("_", " ");
  return `${value.charAt(0).toUpperCase()}${value.slice(1)}`;
}

function WorkingIndicator({
  progress,
}: {
  progress?: ChatStreamProgress | null;
}) {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(
      () => setElapsed(Math.floor((Date.now() - started) / 1000)),
      1000,
    );
    return () => window.clearInterval(timer);
  }, []);

  const minutes = Math.floor(elapsed / 60);
  const seconds = String(elapsed % 60).padStart(2, "0");

  return (
    <div
      className="flex items-center gap-2 py-1 text-caption text-muted-foreground"
      role="status"
      aria-live="polite"
      data-stream-status=""
    >
      <span className="flex gap-1" aria-hidden="true">
        {[0, 1, 2].map((index) => (
          <span
            key={index}
            className="size-1.5 animate-pulse rounded-full bg-primary"
            style={{ animationDelay: `${index * 180}ms` }}
          />
        ))}
      </span>
      <span>{lifecycleLabel(progress)}</span>
      <span
        className="font-mono tabular-nums text-muted-foreground/80"
        aria-hidden="true"
      >
        {minutes}:{seconds}
      </span>
    </div>
  );
}

const CORRECTION_NOTICES: Record<
  NonNullable<ChatStreamProgress["correction"]>,
  string
> = {
  answer_replaced: "Updated after checking the answer against the sources",
  redacted: "Updated: personal details removed",
  blocked: "This draft was withdrawn after a safety check",
  no_answer: "The draft could not be completed",
  revising: "Revising the answer",
  other: "Updated after the final checks",
};

export function draftLabel(progress?: ChatStreamProgress | null): string {
  if (progress?.correction) return CORRECTION_NOTICES[progress.correction];
  if (progress?.provisional) return "Draft · checking before it's final";
  return "Drafting · not final";
}

function StreamingAssistantDraft({
  progress,
}: {
  progress?: ChatStreamProgress | null;
}) {
  const content = progress?.draftContent ?? "";
  if (!content) return null;
  return (
    // One element for the whole turn: a correction replaces its text in
    // place, so nothing is cleared first (no flicker) or shown twice.
    <article
      className="w-full text-chat-assistant-foreground"
      aria-label="Juris AI draft response"
      aria-busy="true"
      data-draft-state={
        progress?.correction
          ? "corrected"
          : progress?.provisional
            ? "provisional"
            : "streaming"
      }
    >
      <p
        className="mb-2 text-caption font-medium text-muted-foreground"
        aria-live="polite"
      >
        {draftLabel(progress)}
      </p>
      <AssistantMarkdown content={content} />
      <span
        className="ml-0.5 inline-block h-4 w-px translate-y-0.5 animate-pulse bg-foreground"
        aria-hidden="true"
      />
    </article>
  );
}

/** Hidden until the message is hovered or focused; always shown on touch. */
const HOVER_ACTION =
  "opacity-0 transition-opacity duration-fast group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100";

function CopyButton({
  text,
  visible = false,
}: {
  text: string;
  /** Shown without hovering (the newest answer). */
  visible?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className={cn("size-7", !visible && HOVER_ACTION)}
      aria-label={copied ? "Copied" : "Copy message"}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        } catch {
          /* ignore */
        }
      }}
    >
      {copied ? (
        <Check
          strokeWidth={ICON_STROKE}
          className={ICON_SIZES.chip}
          aria-hidden="true"
        />
      ) : (
        <Copy
          strokeWidth={ICON_STROKE}
          className={ICON_SIZES.chip}
          aria-hidden="true"
        />
      )}
    </Button>
  );
}

function AttachedFiles({ files }: { files: readonly File[] }) {
  if (!files.length) return null;
  return (
    <div className="mb-3 flex flex-wrap justify-end gap-2">
      {files.map((file) => (
        <span
          key={`${file.name}-${file.size}-${file.lastModified}`}
          className="inline-flex items-center gap-1.5 rounded-md border border-chat-user-foreground/20 bg-chat-user-foreground/10 px-2.5 py-1 text-caption text-chat-user-foreground"
        >
          <FileText
            strokeWidth={ICON_STROKE}
            className={ICON_SIZES.chip}
            aria-hidden="true"
          />
          <span className="max-w-44 truncate">{file.name}</span>
          <span className="text-chat-user-foreground/55">
            {formatFileSize(file.size)}
          </span>
        </span>
      ))}
    </div>
  );
}

function UserMessage({
  content,
  files = [],
  pending = false,
}: {
  content: string;
  files?: readonly File[];
  pending?: boolean;
}) {
  return (
    <div className="group flex justify-end">
      <div className="flex max-w-[80%] flex-col items-end">
        <article
          className={cn(
            "rounded-xl bg-chat-user px-4 py-3 text-chat-user-foreground",
            pending && "opacity-80",
          )}
          aria-label={pending ? "Sending message" : "Your message"}
        >
          <AttachedFiles files={files} />
          <p className="whitespace-pre-wrap break-words text-body leading-6">
            {content}
          </p>
          {pending ? (
            <span className="mt-2 flex items-center justify-end gap-1.5 text-caption text-muted-foreground">
              <LoaderCircle
                strokeWidth={ICON_STROKE}
                className={cn(ICON_SIZES.chip, "animate-spin")}
                aria-hidden="true"
              />
              Sending
            </span>
          ) : null}
        </article>
        {!pending ? <CopyButton text={content} /> : null}
      </div>
    </div>
  );
}

export interface TurnRetry {
  onRetry: () => void;
  disabled: boolean;
  /** Why retry is unavailable (e.g. attachments are no longer in memory). */
  hint?: string;
}

function TurnStatusNotice({
  message,
  retry,
}: {
  message: Message;
  retry?: TurnRetry;
}) {
  const copy = turnStatusCopy(message);
  if (!copy) return null;
  if (copy.tone === "error") {
    return (
      // role="status", not "alert": history rows must not interrupt on load.
      <Alert tone="error" role="status" data-turn-status={message.status}>
        <div className="flex items-start gap-3">
          <AlertTriangle
            className={cn(ICON_SIZES.inline, "mt-0.5 shrink-0")}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          <div className="min-w-0 flex-1">
            <AlertTitle>{copy.title}</AlertTitle>
            <AlertDescription>
              {copy.message}
              {retry?.hint ? (
                <span className="mt-1 block">{retry.hint}</span>
              ) : null}
            </AlertDescription>
          </div>
          {retry ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="shrink-0"
              disabled={retry.disabled}
              onClick={retry.onRetry}
            >
              <RefreshCw
                className={ICON_SIZES.chip}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              Retry
            </Button>
          ) : null}
        </div>
      </Alert>
    );
  }
  const Icon = message.status === "streaming" ? LoaderCircle : CircleSlash;
  return (
    <div
      role="status"
      data-turn-status={message.status}
      className="flex items-start gap-3 rounded-lg border border-border bg-muted px-4 py-3 text-body text-muted-foreground"
    >
      <Icon
        className={cn(ICON_SIZES.inline, "mt-0.5 shrink-0")}
        strokeWidth={ICON_STROKE}
        aria-hidden="true"
      />
      <p>
        <span className="font-medium text-foreground">{copy.title}.</span>{" "}
        {copy.message}
      </p>
    </div>
  );
}

function AnswerActions({
  text,
  latest,
  retry,
  feedback,
  onFeedback,
}: {
  text: string;
  latest: boolean;
  /** Ask the same question again (the newest finished answer only). */
  retry?: TurnRetry;
  feedback?: AnswerFeedback;
  onFeedback: (value: AnswerFeedback) => void;
}) {
  const marks = [
    { value: "good", label: "Good response", Icon: ThumbsUp },
    { value: "bad", label: "Bad response", Icon: ThumbsDown },
  ] as const;
  return (
    <div
      className={cn(
        "mt-2 flex items-center gap-0.5",
        !latest && !feedback && HOVER_ACTION,
      )}
      role="group"
      aria-label="Answer actions"
    >
      <CopyButton text={text} visible />
      {retry ? (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-7"
          aria-label="Retry"
          title={retry.hint ?? "Ask this question again"}
          disabled={retry.disabled}
          onClick={retry.onRetry}
        >
          <RefreshCw
            strokeWidth={ICON_STROKE}
            className={ICON_SIZES.chip}
            aria-hidden="true"
          />
        </Button>
      ) : null}
      {marks.map(({ value, label, Icon }) => (
        <Button
          key={value}
          type="button"
          variant="ghost"
          size="icon"
          className={cn("size-7", feedback === value && "text-foreground")}
          aria-label={label}
          aria-pressed={feedback === value}
          onClick={() => onFeedback(value)}
        >
          <Icon
            strokeWidth={ICON_STROKE}
            className={cn(
              ICON_SIZES.chip,
              feedback === value && "fill-current",
            )}
            aria-hidden="true"
          />
        </Button>
      ))}
    </div>
  );
}

function AssistantMessage({
  message,
  details,
  selectedCitation,
  approval,
  approvalPending,
  approvalError,
  onOpenCitations,
  onApprovalDecision,
  onApprovalResume,
  retry,
  latest = false,
  feedback,
  onFeedback,
}: {
  message: Message;
  retry?: TurnRetry;
  /** The newest answer: its actions show without hovering. */
  latest?: boolean;
  feedback?: AnswerFeedback;
  onFeedback: (value: AnswerFeedback) => void;
  details?: AssistantAnswerDetails;
  selectedCitation?: number;
  approval?: ApprovalMetadata | null;
  approvalPending: boolean;
  approvalError?: string | null;
  onOpenCitations: (
    messageId: string,
    citations: Citation[],
    sources: Source[],
    index: number,
  ) => void;
  onApprovalDecision: (
    approvalId: string,
    decision: ApprovalDecision,
    options?: {
      reason?: string;
      editedPayload?: Record<string, unknown>;
    },
  ) => Promise<void>;
  onApprovalResume?: (
    approvalId: string,
    step: ApprovalStep,
  ) => Promise<void>;
}) {
  // With RAG off for this deployment there is no library to cite: the
  // citations panel is hidden (GET /capabilities), not shown empty.
  const capabilities = useCapabilities();
  const ragOn = ragAvailable(capabilities.data);
  // The badge is UI only: `answer.content` (shown and copied) has no label.
  const answer = presentAnswer(message, ragOn);
  const citations = ragOn
    ? (details?.citations ?? message.metadata.citations ?? [])
    : [];
  const sources = details?.sources ?? message.metadata.sources ?? [];
  const usage = details?.usage ?? message.metadata.usage;
  const agents = message.metadata.agents ?? [];
  const messageApproval = approval ?? message.metadata.approval;

  return (
    <div className="group w-full">
      <article
        className="w-full text-chat-assistant-foreground"
        aria-label="Juris AI response"
      >
        {answer.generalInformation || answer.drafted ? (
          <div className="mb-3 flex flex-wrap items-center gap-1">
            {answer.generalInformation ? (
              <>
                <Badge tone="warning">{GENERAL_INFORMATION_BADGE}</Badge>
                <InfoTip
                  label="About general information"
                  text={GENERAL_INFORMATION_TIPS[answer.generalInformation]}
                />
              </>
            ) : null}
            {answer.drafted ? (
              <Badge tone="warning">{DRAFT_REVIEW_NOTICE}</Badge>
            ) : null}
          </div>
        ) : null}
        {answer.content ? <AssistantMarkdown content={answer.content} /> : null}
        <TurnStatusNotice
          message={message}
          retry={message.status === "failed" ? retry : undefined}
        />
        {citations.length ? (
          <div className="mt-5 border-t border-border pt-4">
            <p className="mb-2 text-label font-semibold uppercase text-muted-foreground">
              Citations
            </p>
            <div className="flex flex-wrap gap-2">
              {citations.map((citation, index) => (
                <CitationChip
                  key={`${citation.title}-${citation.reference ?? index}`}
                  index={index}
                  title={citation.title}
                  selected={selectedCitation === index}
                  onClick={() =>
                    onOpenCitations(message.id, citations, sources, index)
                  }
                />
              ))}
            </div>
          </div>
        ) : sources.length ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-5"
            onClick={() => onOpenCitations(message.id, [], sources, 0)}
          >
            View {sources.length} source{sources.length === 1 ? "" : "s"}
          </Button>
        ) : null}
        {messageApproval ? (
          <ApprovalCard
            approval={messageApproval}
            pending={approvalPending}
            error={approvalError}
            onDecision={(decision, options) =>
              onApprovalDecision(messageApproval.approval_id, decision, options)
            }
            onResume={
              onApprovalResume
                ? (step) => onApprovalResume(messageApproval.approval_id, step)
                : undefined
            }
          />
        ) : null}
        {agents.length || usage?.total_tokens ? (
          <p className="mt-4 font-sans text-caption text-muted-foreground">
            {agents.length ? agents.join(", ") : "Juris AI"}
            {usage?.latency_ms
              ? ` · ${(usage.latency_ms / 1000).toFixed(1)}s`
              : ""}
            {usage?.total_tokens
              ? ` · ${usage.total_tokens.toLocaleString()} tokens`
              : ""}
          </p>
        ) : null}
        {answer.content ? (
          <AnswerActions
            text={answer.content}
            latest={latest}
            retry={message.status === "failed" ? undefined : retry}
            feedback={feedback}
            onFeedback={onFeedback}
          />
        ) : null}
      </article>
    </div>
  );
}

function OperationalMessage({ message }: { message: Message }) {
  const tool = message.role === "tool";
  const Icon = TerminalSquare;
  return (
    <div className="mx-auto flex max-w-2xl items-start gap-2 rounded-md border border-border bg-background px-3 py-2 text-caption leading-5 text-muted-foreground">
      <Icon
        className={cn(ICON_SIZES.chip, "mt-0.5 shrink-0 text-muted-foreground")}
        aria-hidden="true"
        strokeWidth={ICON_STROKE}
      />
      <div>
        <span className="mr-2 text-label font-semibold uppercase">
          {tool ? "Tool" : "System"}
        </span>
        <span className="whitespace-pre-wrap">{message.content}</span>
      </div>
    </div>
  );
}

export function MessageList({
  messages,
  pending,
  streamProgress,
  answerDetails,
  approvalStates,
  approvalPendingId,
  approvalError,
  selectedCitation,
  userFiles,
  hasMore = false,
  loadingMore = false,
  onLoadMore,
  onOpenCitations,
  onApprovalDecision,
  onApprovalResume,
  onRetryTurn,
  retryDisabled = false,
}: {
  messages: Message[];
  pending?: PendingUserMessage;
  streamProgress?: ChatStreamProgress | null;
  answerDetails: Record<string, AssistantAnswerDetails>;
  approvalStates: Record<string, ApprovalMetadata>;
  approvalPendingId?: string;
  approvalError?: { approvalId: string; message: string } | null;
  selectedCitation?: { messageId: string; index: number };
  userFiles: Record<string, File[]>;
  hasMore?: boolean;
  loadingMore?: boolean;
  onLoadMore?: () => Promise<unknown> | void;
  onOpenCitations: (
    messageId: string,
    citations: Citation[],
    sources: Source[],
    index: number,
  ) => void;
  onApprovalDecision: (
    approvalId: string,
    decision: ApprovalDecision,
    options?: {
      reason?: string;
      editedPayload?: Record<string, unknown>;
    },
  ) => Promise<void>;
  onApprovalResume?: (
    approvalId: string,
    step: ApprovalStep,
  ) => Promise<void>;
  /** Re-send the user message of the latest failed turn (design decision 3). */
  onRetryTurn?: (userMessage: Message, files: File[]) => void;
  retryDisabled?: boolean;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  const [showJump, setShowJump] = useState(false);
  const lastMessageId = messages.at(-1)?.id;
  const hasPendingMessage = Boolean(pending);
  const virtualized = shouldVirtualizeMessages(messages.length);
  const retryTarget = onRetryTurn
    ? retryableTurn(messages, { finished: true })
    : null;
  const { feedback, mark } = useAnswerFeedback();
  const latestAnswerId = messages.findLast(
    (message) => message.role === "assistant",
  )?.id;

  function retryFor(message: Message): TurnRetry | undefined {
    if (!retryTarget || retryTarget.assistant.id !== message.id)
      return undefined;
    const { user } = retryTarget;
    const files = userFiles[user.id] ?? [];
    const attached = user.metadata.attachments?.length ?? 0;
    const missingFiles = attached > 0 && files.length < attached;
    return {
      disabled: retryDisabled || Boolean(pending) || missingFiles,
      hint: missingFiles
        ? "Attach the files again and resend to retry this question."
        : undefined,
      onRetry: () => onRetryTurn?.(user, files),
    };
  }
  const virtualizer = useVirtualizer({
    count: messages.length,
    getScrollElement: () => scrollRef.current,
    getItemKey: (index) => messages[index]?.id ?? index,
    estimateSize: (index) => {
      const role = messages[index]?.role;
      return role === "assistant" ? 260 : role === "user" ? 140 : 90;
    },
    overscan: 8,
    enabled: virtualized,
  });

  // Scroll the list itself, never scrollIntoView: that also scrolls every
  // scrollable ancestor (<main>, the shell, the document, iOS's visual
  // viewport), which moved the header and composer off screen. Instant, so
  // a smooth scroll still catching up can't read as the user scrolling up.
  function scrollToEnd(behavior: ScrollBehavior = "auto") {
    const element = scrollRef.current;
    if (element) element.scrollTo({ top: element.scrollHeight, behavior });
  }

  useEffect(() => {
    // Follow new messages and the streaming draft only while at the bottom:
    // a reader who scrolled up stays where they are.
    if (stickToBottom.current) scrollToEnd();
  }, [lastMessageId, hasPendingMessage, streamProgress?.draftContent.length]);

  async function loadMore() {
    const element = scrollRef.current;
    const previousHeight = element?.scrollHeight ?? 0;
    const previousTop = element?.scrollTop ?? 0;
    await onLoadMore?.();
    window.requestAnimationFrame(() => {
      if (element) {
        element.scrollTop =
          previousTop + Math.max(0, element.scrollHeight - previousHeight);
      }
    });
  }

  function messageFor(message: Message) {
    if (message.role === "user") {
      return (
        <UserMessage content={message.content} files={userFiles[message.id]} />
      );
    }
    if (message.role !== "assistant") {
      return <OperationalMessage message={message} />;
    }
    return (
      <AssistantMessage
        message={message}
        retry={retryFor(message)}
        latest={message.id === latestAnswerId && !pending}
        feedback={feedback[message.id]}
        onFeedback={(value) => mark(message.id, value)}
        details={answerDetails[message.id]}
        selectedCitation={
          selectedCitation?.messageId === message.id
            ? selectedCitation.index
            : undefined
        }
        approval={
          message.metadata.approval
            ? currentApproval(
                message.metadata.approval,
                approvalStates[message.metadata.approval.approval_id],
              )
            : undefined
        }
        approvalPending={
          approvalPendingId === message.metadata.approval?.approval_id
        }
        approvalError={
          approvalError &&
          approvalError.approvalId === message.metadata.approval?.approval_id
            ? approvalError.message
            : null
        }
        onOpenCitations={onOpenCitations}
        onApprovalDecision={onApprovalDecision}
        onApprovalResume={onApprovalResume}
      />
    );
  }

  return (
    <div
      ref={scrollRef}
      role="log"
      aria-label="Conversation messages"
      tabIndex={0}
      data-page-gutter=""
      className={cn(
        "relative min-h-0 flex-1 overflow-y-auto outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        PAGE_GUTTER,
      )}
      onScroll={() => {
        const el = scrollRef.current;
        if (!el) return;
        const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
        stickToBottom.current = distance < 80;
        setShowJump(distance > 120);
      }}
    >
      <div className="mx-auto flex min-h-full w-full max-w-chat flex-col py-6">
        {hasMore ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="mx-auto mb-6"
            disabled={loadingMore}
            onClick={() => void loadMore()}
          >
            {loadingMore ? (
              <LoaderCircle
                strokeWidth={ICON_STROKE}
                className={cn(ICON_SIZES.chip, "animate-spin")}
                aria-hidden="true"
              />
            ) : null}
            {loadingMore ? "Loading…" : "Load more history"}
          </Button>
        ) : null}

        {!messages.length && !pending ? (
          <div className="m-auto max-w-md py-16 text-center">
            <h2 className="text-h2 font-semibold">Ask the first question</h2>
            <p className="mt-2 text-body leading-6 text-muted-foreground">
              Add context, name the jurisdiction, or attach a document for
              review.
            </p>
          </div>
        ) : (
          <>
            {virtualized ? (
              <div
                className="relative w-full"
                style={{ height: virtualizer.getTotalSize() }}
                data-virtualized="true"
              >
                {virtualizer.getVirtualItems().map((row) => (
                  <div
                    key={row.key}
                    ref={virtualizer.measureElement}
                    data-index={row.index}
                    className="absolute left-0 top-0 w-full pb-6"
                    style={{ transform: `translateY(${row.start}px)` }}
                  >
                    {messageFor(messages[row.index])}
                  </div>
                ))}
              </div>
            ) : (
              <div className="mt-auto space-y-6" data-virtualized="false">
                {messages.map((message) => (
                  <div key={message.id}>{messageFor(message)}</div>
                ))}
              </div>
            )}
            {pending ? (
              <div className="mt-6 space-y-6">
                <UserMessage
                  content={pending.content}
                  files={pending.files}
                  pending
                />
                <WorkingIndicator progress={streamProgress} />
                <StreamingAssistantDraft progress={streamProgress} />
              </div>
            ) : null}
          </>
        )}
      </div>
      {showJump ? (
        <Button
          type="button"
          size="icon"
          variant="outline"
          className="absolute bottom-4 left-1/2 size-9 -translate-x-1/2 rounded-full shadow-sm"
          aria-label="Scroll to bottom"
          onClick={() => {
            stickToBottom.current = true;
            scrollToEnd("smooth");
            setShowJump(false);
          }}
        >
          <ArrowDown
            strokeWidth={ICON_STROKE}
            className={ICON_SIZES.inline}
            aria-hidden="true"
          />
        </Button>
      ) : null}
    </div>
  );
}
