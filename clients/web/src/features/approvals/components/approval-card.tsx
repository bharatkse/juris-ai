"use client";

import { useEffect, useState } from "react";
import {
  Ban,
  CheckCircle2,
  Clock3,
  Pencil,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
  XCircle,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { ApprovalStep } from "@/features/approvals/api";
import {
  ApprovalDraftView,
  IntegrationsLink,
  needsConnection,
} from "@/features/approvals/components/approval-draft";
import { GoogleQuestion } from "@/features/approvals/components/google-question";
import { draftFields, editedPayload } from "@/features/approvals/draft";
import {
  approvalDraftErrorText,
  approvalOutcome,
  approvalRetryWait,
  effectiveApprovalStatus,
  formatApprovalCountdown,
  secondsUntilApprovalExpiry,
} from "@/features/approvals/logic";
import { useApprovalDraft } from "@/features/approvals/queries";
import { COPY } from "@/constants/copy";
import type {
  ApprovalDecision,
  ApprovalMetadata,
  ApprovalStatus,
} from "@/types/api";
import { cn } from "@/lib/utils";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";

const statusConfig: Record<
  Exclude<ApprovalStatus, "waiting">,
  { label: string; className: string; icon: typeof CheckCircle2 }
> = {
  approved: {
    label: "Approved",
    className: "border-success/30 bg-success/15 text-success",
    icon: CheckCircle2,
  },
  rejected: {
    label: "Rejected",
    className: "border-danger/30 bg-danger/15 text-danger",
    icon: XCircle,
  },
  expired: {
    label: "Expired",
    className: "border-danger/30 bg-danger/15 text-danger",
    icon: Clock3,
  },
  cancelled: {
    label: "Cancelled",
    className: "border-danger/30 bg-danger/15 text-danger",
    icon: Ban,
  },
  edited: {
    label: "Updated",
    className: "border-success/30 bg-success/15 text-success",
    icon: CheckCircle2,
  },
};

export function ApprovalCard({
  approval,
  pending = false,
  error,
  onDecision,
  onResume,
}: {
  approval: ApprovalMetadata;
  pending?: boolean;
  error?: string | null;
  onDecision: (
    decision: ApprovalDecision,
    options?: {
      reason?: string;
      editedPayload?: Record<string, unknown>;
      draftFingerprint?: string;
    },
  ) => Promise<void>;
  onResume?: (step: ApprovalStep) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  // The edited texts, and the message they started from: a newer one drops them.
  const [edit, setEdit] = useState<{
    fingerprint: string;
    values: Record<string, string>;
  } | null>(null);
  const [now, setNow] = useState(Date.now());
  const status = effectiveApprovalStatus(approval, now);
  const seconds = secondsUntilApprovalExpiry(approval.expires_at, now);
  const countdown = formatApprovalCountdown(seconds);
  const retryWait = approvalRetryWait(approval, now);
  // A retry of a message that wasn't sent sends it, so it is shown as well.
  const retrySends = approval.send_outcome === "not_sent" && approval.can_retry;
  const confirming = approval.send_outcome === "needs_confirmation";
  const shown = Boolean(retrySends) || confirming;
  const message = useApprovalDraft(
    approval.approval_id,
    status === "waiting" || shown,
  );
  const draft = message.isFetching || message.isError ? undefined : message.data;
  const canApprove = Boolean(draft?.route) && !needsConnection(draft!);
  const editing = draft && edit?.fingerprint === draft.fingerprint ? edit : null;
  const changes =
    draft && editing ? editedPayload(draftFields(draft), editing.values) : {};

  // Offers the retry as soon as the send limit has room again.
  useEffect(() => {
    if (retryWait === 0) return;
    const timer = window.setTimeout(() => setNow(Date.now()), retryWait);
    return () => window.clearTimeout(timer);
  }, [retryWait]);

  useEffect(() => {
    const initialSeconds = secondsUntilApprovalExpiry(approval.expires_at);
    if (
      approval.status !== "waiting" ||
      initialSeconds === null ||
      initialSeconds === 0
    ) {
      return;
    }
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [approval.expires_at, approval.status]);

  if (status !== "waiting") {
    const config = statusConfig[status];
    const outcome = approvalOutcome(approval, now);
    const canRetry = Boolean(onResume && approval.can_retry) && retryWait === 0;
    const canRenew = Boolean(onResume && approval.can_renew);
    const problem = outcome?.tone === "problem";
    const Icon = problem
      ? TriangleAlert
      : outcome?.tone === "busy"
        ? Clock3
        : config.icon;
    return (
      <div
        className={cn(
          "mt-5 flex flex-wrap items-center gap-2 rounded-md border px-3 py-2.5 font-sans text-body",
          problem
            ? "border-warning/30 bg-warning/15 text-warning"
            : confirming
              ? "border-primary/35 bg-citation/30 text-foreground"
              : config.className,
        )}
        role="status"
      >
        <Icon
          className={cn(ICON_SIZES.inline, "shrink-0")}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
        <span className="font-semibold">
          {confirming ? "Confirm with Google" : config.label}
        </span>
        <span className="text-caption opacity-80">
          {outcome?.text ??
            (status === "approved"
              ? "The external action was authorized."
              : status === "rejected"
                ? "The external action was not authorized."
                : status === "expired"
                  ? "Send a new message to request this action again."
                  : status === "cancelled"
                    ? "Nothing was sent. The conversation was deleted first."
                    : "The approval was updated.")}
        </span>
        {canRetry ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="ml-auto"
            loading={pending}
            onClick={() => void onResume?.({ kind: "retry" })}
          >
            <RefreshCw
              className={ICON_SIZES.chip}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            {approval.send_outcome === "unknown" ? "Check again" : "Retry"}
          </Button>
        ) : null}
        {canRenew ? (
          <span className="ml-auto flex items-center gap-3 text-caption">
            {approval.not_sent_reason === "connection_ended" ? (
              <IntegrationsLink />
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              loading={pending}
              onClick={() => void onResume?.({ kind: "renew" })}
            >
              Review again
            </Button>
          </span>
        ) : null}
        {/* Once the card can't be retried, its own text says how it went. */}
        {error && (canRetry || canRenew || confirming) && !pending ? (
          <p className="basis-full text-caption leading-5" role="alert">
            {error}
          </p>
        ) : null}
        {shown && draft ? (
          <div className="basis-full">
            <ApprovalDraftView id={`approval-${approval.approval_id}`} draft={draft} />
          </div>
        ) : null}
        {confirming && onResume ? (
          <div className="basis-full">
            <GoogleQuestion
              key={approval.approval_id}
              approvalId={approval.approval_id}
              pending={pending}
              draftShown={Boolean(draft)}
              onAnswer={(allow) => void onResume({ kind: "answer", allow })}
              onEnded={() => void onResume({ kind: "retry" })}
            />
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <section
      className="mt-5 rounded-md border border-primary/35 border-l-[3px] border-l-primary bg-citation/30 p-4 font-sans"
      aria-labelledby={`approval-${approval.approval_id}-title`}
    >
      <div className="flex items-start gap-3">
        <span className="grid size-9 shrink-0 place-items-center rounded-full bg-citation text-primary">
          <ShieldAlert
            className={ICON_SIZES.inline}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3
              id={`approval-${approval.approval_id}-title`}
              className="text-body font-semibold text-foreground"
            >
              Approval required
            </h3>
            {countdown ? (
              <span className="flex items-center gap-1 font-mono text-caption text-muted-foreground">
                <Clock3
                  className={ICON_SIZES.chip}
                  strokeWidth={ICON_STROKE}
                  aria-hidden="true"
                />
                expires in {countdown}
              </span>
            ) : null}
          </div>
          <p className="mt-1 text-caption leading-5 text-muted-foreground">
            {COPY.approvalReview}
          </p>
        </div>
      </div>

      <div className="mt-4">
        {draft ? (
          <ApprovalDraftView
            key={draft.fingerprint}
            id={`approval-${approval.approval_id}`}
            draft={draft}
            values={editing?.values}
            disabled={pending}
            onChange={(name, value) =>
              setEdit((current) =>
                current && {
                  ...current,
                  values: { ...current.values, [name]: value },
                },
              )
            }
          />
        ) : message.isFetching ? (
          <p className="text-caption leading-5 text-muted-foreground" role="status">
            {COPY.approvalDraftLoading}
          </p>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-caption leading-5 text-danger" role="alert">
              {approvalDraftErrorText(message.error)}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void message.refetch()}
            >
              <RefreshCw
                className={ICON_SIZES.chip}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              Load again
            </Button>
          </div>
        )}
      </div>

      <div className="mt-4 space-y-2">
        <Label htmlFor={`approval-${approval.approval_id}-reason`}>
          Decision reason (optional)
        </Label>
        <Input
          id={`approval-${approval.approval_id}-reason`}
          value={reason}
          maxLength={500}
          disabled={pending}
          placeholder="Add context for this decision"
          onChange={(event) => setReason(event.target.value)}
        />
      </div>

      {error ? (
        <p className="mt-3 flex items-start gap-1.5 text-caption leading-5 text-danger" role="alert">
          <Ban
            className={cn(ICON_SIZES.chip, "mt-0.5 shrink-0")}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          {error}
        </p>
      ) : null}

      <div className="mt-4 flex flex-wrap gap-2">
        {editing ? null : (
          <Button
            type="button"
            variant="primary"
            size="sm"
            loading={pending}
            disabled={!canApprove || draft!.invalid_fields.length > 0}
            onClick={() =>
              void onDecision("approve", {
                reason: reason.trim() || undefined,
                draftFingerprint: draft?.fingerprint,
              })
            }
          >
            Approve
          </Button>
        )}
        {editing ? (
          <Button
            type="button"
            variant="primary"
            size="sm"
            loading={pending}
            disabled={!canApprove || Object.keys(changes).length === 0}
            onClick={() =>
              void onDecision("edit", {
                reason: reason.trim() || undefined,
                editedPayload: changes,
                draftFingerprint: draft?.fingerprint,
              })
            }
          >
            Approve with changes
          </Button>
        ) : null}
        <Button
          type="button"
          variant="destructive"
          size="sm"
          disabled={pending}
          onClick={() =>
            void onDecision("reject", {
              reason: reason.trim() || undefined,
            })
          }
        >
          Reject
        </Button>
        {editing ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={pending}
            onClick={() => setEdit(null)}
          >
            Discard changes
          </Button>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={pending || !draft?.route}
            onClick={() =>
              draft && setEdit({ fingerprint: draft.fingerprint, values: {} })
            }
          >
            <Pencil
              className={ICON_SIZES.chip}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            Edit
          </Button>
        )}
      </div>
    </section>
  );
}
