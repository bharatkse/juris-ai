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
import { Textarea } from "@/components/ui/textarea";
import { approvalToolPayload } from "@/features/approvals/api";
import {
  approvalOutcome,
  approvalRetryWait,
  effectiveApprovalStatus,
  formatApprovalCountdown,
  secondsUntilApprovalExpiry,
} from "@/features/approvals/logic";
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

function prettyPayload(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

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
    },
  ) => Promise<void>;
  onResume?: () => Promise<void>;
}) {
  const payload = approvalToolPayload(approval);
  const [reason, setReason] = useState("");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(() =>
    payload != null ? prettyPayload(payload) : "{\n  \n}",
  );
  const [parseError, setParseError] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());
  const status = effectiveApprovalStatus(approval, now);
  const seconds = secondsUntilApprovalExpiry(approval.expires_at, now);
  const countdown = formatApprovalCountdown(seconds);
  const retryWait = approvalRetryWait(approval, now);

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
            : config.className,
        )}
        role="status"
      >
        <Icon
          className={cn(ICON_SIZES.inline, "shrink-0")}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
        <span className="font-semibold">{config.label}</span>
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
            onClick={() => void onResume?.()}
          >
            <RefreshCw
              className={ICON_SIZES.chip}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            Retry
          </Button>
        ) : null}
        {/* Once the card can't be retried, its own text says how it went. */}
        {error && canRetry && !pending ? (
          <p className="basis-full text-caption leading-5" role="alert">
            {error}
          </p>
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
            Review the exact payload below. Approve runs that payload; Edit
            sends a replacement JSON as <code>edited_payload</code>.
          </p>
        </div>
      </div>

      <div className="mt-4">
        <p className="mb-1 text-label font-semibold uppercase text-muted-foreground">
          Tool payload
        </p>
        {payload == null && !editing ? (
          <p className="text-caption leading-5 text-muted-foreground" role="note">
            {COPY.approvalPayloadMissing}
          </p>
        ) : editing ? (
          <Textarea
            aria-label="Edited tool payload"
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
              setParseError(null);
            }}
            disabled={pending}
            className="min-h-32 font-mono text-caption"
          />
        ) : (
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border bg-surface p-3 font-mono text-caption leading-5">
            {prettyPayload(payload)}
          </pre>
        )}
        {parseError ? (
          <p className="mt-2 text-caption text-danger" role="alert">
            {parseError}
          </p>
        ) : null}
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
        <Button
          type="button"
          variant="primary"
          size="sm"
          loading={pending}
          onClick={() =>
            void onDecision("approve", {
              reason: reason.trim() || undefined,
            })
          }
        >
          Approve
        </Button>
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
            onClick={() => {
              try {
                const parsed = JSON.parse(draft) as unknown;
                if (
                  typeof parsed !== "object" ||
                  parsed === null ||
                  Array.isArray(parsed)
                ) {
                  setParseError("edited_payload must be a JSON object.");
                  return;
                }
                void onDecision("edit", {
                  reason: reason.trim() || undefined,
                  editedPayload: parsed as Record<string, unknown>,
                });
              } catch {
                setParseError("Payload must be valid JSON.");
              }
            }}
          >
            Submit edit
          </Button>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={pending}
            onClick={() => setEditing(true)}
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
