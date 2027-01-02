"use client";

import { useEffect, useRef } from "react";
import { RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { COPY } from "@/constants/copy";
import { approvalDraftErrorText } from "@/features/approvals/logic";
import { useGoogleQuestion } from "@/features/approvals/queries";
import { visibleText } from "@/features/approvals/visible-text";

/**
 * Google's question about an approved email, as plain text. Only these buttons
 * answer it, and there is none that would stop Google from asking again.
 */
export function GoogleQuestion({
  approvalId,
  pending,
  draftShown,
  onAnswer,
  onEnded,
}: {
  approvalId: string;
  pending: boolean;
  /** Our own message is on the card, to compare with. */
  draftShown: boolean;
  onAnswer: (allow: boolean) => void;
  /** The question isn't open any more: find out how the send ended. */
  onEnded: () => void;
}) {
  const question = useGoogleQuestion(approvalId);
  const asked =
    !question.isFetching && question.data?.outcome === "needs_confirmation"
      ? question.data
      : undefined;
  const open = Boolean(asked?.text);
  const ended = question.isSuccess && !question.isFetching && !open;
  const told = useRef(false);

  useEffect(() => {
    if (!ended || told.current) return;
    told.current = true;
    onEnded();
  }, [ended, onEnded]);

  const text = (value: string | null | undefined) =>
    visibleText(value ?? "", { multiline: true });

  return (
    <div className="space-y-3">
      {asked && open ? (
        <div className="rounded-md border border-border bg-surface p-3 text-body leading-6 text-foreground">
          <p className="text-label font-semibold uppercase text-muted-foreground">
            Google asks
          </p>
          <p className="mt-0.5 font-semibold">{text(asked.title).text}</p>
          <div
            data-field="google-question"
            dir="ltr"
            className="mt-2 whitespace-pre-wrap [overflow-wrap:anywhere]"
          >
            {text(asked.text).text}
          </div>
          {text(asked.text).hidden ? (
            <p role="note" className="mt-1 text-caption leading-5 text-warning">
              {COPY.approvalHiddenCharacters}
            </p>
          ) : null}
        </div>
      ) : question.isError || (ended && !pending) ? (
        <div className="flex flex-wrap items-center gap-2">
          <p role="alert" className="text-caption leading-5">
            {approvalDraftErrorText(question.error, COPY.googleQuestionFailed)}
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void question.refetch()}
          >
            <RefreshCw
              className={ICON_SIZES.chip}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            Load again
          </Button>
        </div>
      ) : (
        <p role="status" className="text-caption leading-5">
          {COPY.googleQuestionLoading}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="primary"
          size="sm"
          loading={pending}
          disabled={!open || !draftShown}
          onClick={() => onAnswer(true)}
        >
          Allow once
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={pending || ended}
          onClick={() => onAnswer(false)}
        >
          Don&apos;t allow
        </Button>
      </div>
    </div>
  );
}
