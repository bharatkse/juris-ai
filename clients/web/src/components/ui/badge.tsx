import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

const TONES = {
  muted: "border-border text-muted-foreground",
  // Text stays the foreground colour: amber text on the tinted fill would
  // miss the contrast ratio in the light theme.
  warning: "border-warning/40 bg-warning/10 text-foreground",
} as const;

export type BadgeTone = keyof typeof TONES;

/** A small rounded label: a status or a source, never a control. */
export function Badge({
  children,
  tone = "muted",
  className,
}: {
  children: ReactNode;
  tone?: BadgeTone;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-caption",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
