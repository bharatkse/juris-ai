"use client";

import {
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
} from "react";
import { ArrowUp, FileText, Paperclip, Square, X } from "lucide-react";

import { PAGE_GUTTER } from "@/components/layout/page-container";
import { LegalDisclaimer } from "@/components/legal-disclaimer";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  addValidatedFiles,
  CHAT_FILE_ACCEPT,
  formatFileSize,
  MAX_CHAT_FILES,
  MAX_CHAT_MESSAGE_LENGTH,
  validateChatMessage,
} from "@/features/chat/files";
import type { SendMessageInput } from "@/features/chat/queries";
import { ComposerModelPicker } from "@/features/models/components/composer-model-picker";
import { UsageNotice } from "@/features/usage/components/usage-notice";
import { useComposerUsage } from "@/features/usage/queries";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { cn } from "@/lib/utils";

/** The textarea's tallest, as a share of the viewport (`max-h-[40dvh]`). */
const MAX_HEIGHT_SHARE = 0.4;
/** On a very short screen it still shows a few lines. */
const MIN_MAX_HEIGHT = 96;

export function Composer({
  initialPrompt = "",
  expectsFile = false,
  sending,
  sendBlocked = false,
  resetVersion = 0,
  statusMessage,
  onSend,
  onStop,
  centered = false,
  inset = true,
}: {
  initialPrompt?: string;
  expectsFile?: boolean;
  sending: boolean;
  sendBlocked?: boolean;
  resetVersion?: number;
  statusMessage?: string | null;
  onSend: (input: SendMessageInput) => Promise<boolean | void>;
  onStop?: () => void;
  centered?: boolean;
  /** Pad with the page gutter (full-bleed views); false inside a PageContainer. */
  inset?: boolean;
}) {
  const usage = useComposerUsage();
  const blocked = sendBlocked || usage.locked !== null;
  const [message, setMessage] = useState(initialPrompt);
  const [files, setFiles] = useState<File[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // The text last handed to onSend. The input stays editable while a turn
  // streams, so a reset only clears the box if it still holds that text and
  // a draft typed in the meantime survives.
  const lastSentRef = useRef<string | null>(null);

  useEffect(() => {
    setMessage(initialPrompt);
  }, [initialPrompt]);

  useEffect(() => {
    if (resetVersion > 0) {
      const sent = lastSentRef.current;
      setMessage((current) =>
        sent === null || current.trim() === sent ? "" : current,
      );
      setFiles([]);
      setErrors([]);
    }
  }, [resetVersion]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    // Grows with the text up to 40% of the viewport, then scrolls inside.
    const max = Math.max(MIN_MAX_HEIGHT, window.innerHeight * MAX_HEIGHT_SHARE);
    el.style.height = `${Math.min(el.scrollHeight, max)}px`;
  }, [message]);

  function addFiles(incoming: readonly File[]) {
    const result = addValidatedFiles(files, incoming);
    setFiles(result.files);
    setErrors(result.errors);
  }

  async function submit(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault();
    if (blocked || sending) return;
    const messageError = validateChatMessage(message);
    if (messageError) {
      setErrors([messageError]);
      return;
    }
    if (expectsFile && files.length === 0) {
      setErrors(["Attach a contract before sending this review prompt."]);
      return;
    }

    setErrors([]);
    const text = message.trim();
    lastSentRef.current = text;
    try {
      const sent = await onSend({ message: text, files });
      if (sent === false) return;
      setMessage((current) => (current.trim() === text ? "" : current));
      setFiles([]);
    } catch {
      // The mutation error is rendered by the parent; preserve the draft.
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (sending) return;
    addFiles(Array.from(event.dataTransfer.files));
  }

  return (
    <div
      data-page-gutter={inset ? "" : undefined}
      className={cn(
        "shrink-0 bg-background pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2",
        inset && PAGE_GUTTER,
        centered && "pt-4",
      )}
    >
      <form
        ref={formRef}
        className="mx-auto w-full max-w-chat"
        onSubmit={submit}
        noValidate
      >
        <UsageNotice usage={usage} />
        {errors.length ? (
          <Alert tone="error" className="mb-2">
            <AlertDescription>
              {errors.map((error) => (
                <span className="block" key={error}>
                  {error}
                </span>
              ))}
            </AlertDescription>
          </Alert>
        ) : statusMessage ? (
          <Alert tone="info" className="mb-2 py-2">
            <AlertDescription>{statusMessage}</AlertDescription>
          </Alert>
        ) : expectsFile && files.length === 0 ? (
          <Alert tone="warning" className="mb-2 py-2">
            <AlertDescription>
              This contract-review starter expects a file attachment.
            </AlertDescription>
          </Alert>
        ) : null}

        <div
          className={cn(
            "rounded-3xl border border-border bg-surface px-4 py-3 shadow-sm transition-colors duration-fast focus-within:border-primary/50",
            dragging && "border-primary bg-hover ring-2 ring-ring/20",
          )}
          onDragEnter={(event) => {
            event.preventDefault();
            if (!sending) setDragging(true);
          }}
          onDragOver={(event) => event.preventDefault()}
          onDragLeave={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node)) {
              setDragging(false);
            }
          }}
          onDrop={handleDrop}
        >
          {files.length ? (
            <div className="flex flex-wrap gap-2 pb-2">
              {files.map((file, index) => (
                <span
                  key={`${file.name}-${file.size}-${file.lastModified}`}
                  className="inline-flex max-w-full items-center gap-2 rounded-md border border-border bg-hover px-2.5 py-1.5 text-caption text-muted-foreground"
                >
                  <FileText
                    className={cn(ICON_SIZES.chip, "shrink-0 text-primary")}
                    strokeWidth={ICON_STROKE}
                    aria-hidden="true"
                  />
                  <span className="max-w-48 truncate">{file.name}</span>
                  <span className="shrink-0">{formatFileSize(file.size)}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={`Remove ${file.name}`}
                    disabled={sending}
                    onClick={() =>
                      setFiles((current) =>
                        current.filter((_, fileIndex) => fileIndex !== index),
                      )
                    }
                  >
                    <X
                      className={ICON_SIZES.chip}
                      strokeWidth={ICON_STROKE}
                      aria-hidden="true"
                    />
                  </Button>
                </span>
              ))}
            </div>
          ) : null}

          {dragging ? (
            <div className="pointer-events-none flex min-h-[76px] items-center justify-center text-body font-medium text-muted-foreground">
              Drop files to attach
            </div>
          ) : (
            <textarea
              ref={textareaRef}
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  void submit();
                }
              }}
              maxLength={MAX_CHAT_MESSAGE_LENGTH}
              rows={1}
              aria-describedby={sending ? "composer-sending-hint" : undefined}
              className="max-h-[max(6rem,40dvh)] min-h-[44px] w-full resize-none overflow-y-auto bg-transparent px-1 py-2 text-body leading-6 text-foreground outline-none placeholder:text-muted-foreground"
              placeholder="Ask a legal question or attach a contract…"
              aria-label="Legal question"
            />
          )}

          <div className="flex items-center justify-between gap-3 pt-1">
            <div className="flex min-w-0 items-center gap-1">
              <input
                ref={inputRef}
                id="composer-files"
                type="file"
                multiple
                accept={CHAT_FILE_ACCEPT}
                className="sr-only"
                tabIndex={-1}
                aria-label="Attach documents"
                onChange={(event) => {
                  addFiles(Array.from(event.target.files ?? []));
                  event.target.value = "";
                }}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-8"
                disabled={sending || files.length >= MAX_CHAT_FILES}
                aria-label="Attach files"
                onClick={() => inputRef.current?.click()}
              >
                <Paperclip
                  className={ICON_SIZES.inline}
                  strokeWidth={ICON_STROKE}
                  aria-hidden="true"
                />
              </Button>
              <ComposerModelPicker disabled={sending} />
            </div>
            {/* Separate keys: Stop must not become the Send element. A stop
                settles before the click's default action, and a reused
                element is type="submit" by then, so the form re-sent. */}
            {sending && onStop ? (
              <Button
                key="stop"
                type="button"
                size="icon"
                className="size-8 rounded-full"
                aria-label="Stop"
                onClick={onStop}
              >
                <Square
                  className={cn(ICON_SIZES.chip, "fill-current")}
                  strokeWidth={ICON_STROKE}
                  aria-hidden="true"
                />
              </Button>
            ) : (
              <Button
                key="send"
                type="submit"
                size="icon"
                className="size-8 rounded-full"
                loading={sending}
                disabled={!message.trim() || blocked}
                aria-label="Send"
              >
                <ArrowUp
                  className={ICON_SIZES.inline}
                  strokeWidth={ICON_STROKE}
                  aria-hidden="true"
                />
              </Button>
            )}
          </div>
        </div>
        {sending ? (
          <span id="composer-sending-hint" className="sr-only">
            You can type your next message while this answer is written; send it
            when it finishes.
          </span>
        ) : null}
        <LegalDisclaimer className="mx-auto mt-2 max-w-xl justify-center text-center" />
      </form>
    </div>
  );
}
