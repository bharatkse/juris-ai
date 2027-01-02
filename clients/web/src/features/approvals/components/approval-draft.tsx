"use client";

import Link from "next/link";
import { useState } from "react";
import { TriangleAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { COPY } from "@/constants/copy";
import {
  draftFields,
  fieldLabel,
  type DraftField,
} from "@/features/approvals/draft";
import {
  addressWarnings,
  visibleText,
} from "@/features/approvals/visible-text";
import { cn } from "@/lib/utils";
import type { ApprovalDraft } from "@/types/api";

const FOLDED_LINES = 12;

const ADDRESS_COPY = {
  mixed: COPY.approvalMixedAlphabets,
  foreign: COPY.approvalForeignLetters,
  encoded: COPY.approvalEncodedDomain,
} as const;

function Warnings({ field, value }: { field: DraftField; value: string }) {
  const { hidden } = visibleText(value, field);
  const warnings = [
    ...(hidden ? [COPY.approvalHiddenCharacters] : []),
    ...(field.address
      ? addressWarnings(value).map((kind) => ADDRESS_COPY[kind])
      : []),
  ];
  return warnings.map((text) => (
    <p
      key={text}
      role="note"
      className="mt-1 flex items-start gap-1.5 text-caption leading-5 text-warning"
    >
      <TriangleAlert
        className={cn(ICON_SIZES.chip, "mt-0.5 shrink-0")}
        strokeWidth={ICON_STROKE}
        aria-hidden="true"
      />
      {text}
    </p>
  ));
}

/** Plain text only: nothing in a message becomes HTML, Markdown or a link. */
function FieldText({ field, value }: { field: DraftField; value: string }) {
  const [open, setOpen] = useState(false);
  const { text } = visibleText(value, field);
  const lines = text.split("\n");
  const more = lines.length - FOLDED_LINES;
  const folded = more > 0 && !open;
  return (
    <>
      <div
        data-field={field.name}
        dir="ltr"
        className={cn(
          "whitespace-pre-wrap [overflow-wrap:anywhere]",
          field.address && "font-mono",
        )}
      >
        {folded ? lines.slice(0, FOLDED_LINES).join("\n") : text}
      </div>
      {folded ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-2"
          onClick={() => setOpen(true)}
        >
          {more} more {more === 1 ? "line" : "lines"}. Show all
        </Button>
      ) : null}
    </>
  );
}

function routeText(draft: ApprovalDraft): string {
  if (!draft.route) return COPY.approvalNoRoute;
  return `Goes out through: ${
    draft.route.sandbox
      ? "Test server (sandbox)"
      : draft.route.needs_connection
        ? "your Gmail account"
        : draft.route.server
  }`;
}

/** Whether it can't be approved until the user connects Gmail. */
export const needsConnection = (draft: ApprovalDraft) =>
  Boolean(draft.route?.needs_connection) && !draft.sender;

export function IntegrationsLink() {
  return (
    <Link
      href="/settings/integrations"
      className="underline underline-offset-4"
    >
      Open Integrations
    </Link>
  );
}

/** The message an approval is for, as it will be sent. */
export function ApprovalDraftView({
  id,
  draft,
  values,
  disabled = false,
  onChange,
}: {
  /** Makes the form's field IDs unique on the page. */
  id: string;
  draft: ApprovalDraft;
  /** The edited texts by field name; without them nothing can be changed. */
  values?: Readonly<Record<string, string>>;
  disabled?: boolean;
  onChange?: (name: string, value: string) => void;
}) {
  return (
    <div className="space-y-3 rounded-md border border-border bg-surface p-3 text-body leading-6 text-foreground">
      <p className="text-caption text-muted-foreground">{routeText(draft)}</p>
      {draft.sender ? (
        <p data-field="sender" className="text-caption text-muted-foreground">
          From: <span className="font-mono">{draft.sender}</span>
        </p>
      ) : null}
      {needsConnection(draft) ? (
        <p role="note" className="text-caption leading-5 text-warning">
          {COPY.approvalNotConnected} <IntegrationsLink />
        </p>
      ) : null}
      <dl className="space-y-3">
        {draftFields(draft).map((field) => {
          const inputId = `${id}-${field.name}`;
          const editing = values !== undefined && field.editable;
          const value = values?.[field.name] ?? field.value;
          const props = {
            id: inputId,
            value,
            disabled,
            "aria-invalid": draft.invalid_fields.includes(field.name),
            onChange: (
              event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
            ) => onChange?.(field.name, event.target.value),
          };
          return (
            <div key={field.name}>
              <dt className="text-label font-semibold uppercase text-muted-foreground">
                {editing ? (
                  <Label htmlFor={inputId}>{field.label}</Label>
                ) : (
                  field.label
                )}
              </dt>
              <dd className="mt-0.5">
                {!editing ? (
                  <FieldText field={field} value={value} />
                ) : field.multiline ? (
                  <Textarea {...props} className="min-h-32" />
                ) : (
                  <Input
                    {...props}
                    className={field.address ? "font-mono" : undefined}
                  />
                )}
                {editing && visibleText(value, field).hidden ? (
                  <FieldText field={field} value={value} />
                ) : null}
                <Warnings field={field} value={value} />
              </dd>
            </div>
          );
        })}
      </dl>
      {draft.invalid_fields.length ? (
        <p role="note" className="text-caption leading-5 text-warning">
          {COPY.approvalDraftInvalid} {draft.invalid_fields.map(fieldLabel).join(", ")}.
        </p>
      ) : null}
    </div>
  );
}
