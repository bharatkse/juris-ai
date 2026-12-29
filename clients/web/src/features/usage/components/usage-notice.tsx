"use client";

import Link from "next/link";
import { Gauge, Lock } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import {
  formatResetTime,
  percentUsed,
  windowName,
} from "@/features/usage/format";
import type { ComposerUsage } from "@/features/usage/meters";
import { cn } from "@/lib/utils";

export const USAGE_PAGE_HREF = "/settings/usage";

function capitalize(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

/**
 * Above the composer: the lock when a usage window is used up, otherwise a
 * warning from 80% of a window. Nothing below 80% or without a limit.
 */
export function UsageNotice({
  usage,
  now,
}: {
  usage: ComposerUsage;
  now?: Date;
}) {
  const { locked, warning } = usage;
  const details = locked ?? warning;
  if (details === null) return null;
  const name = windowName(details.window);
  const resets = formatResetTime(details.resetsAt, now);
  const Icon = locked ? Lock : Gauge;

  return (
    <Alert tone="warning" className="mb-2 py-2" data-testid="usage-notice">
      <div className="flex items-start gap-3">
        <Icon
          className={cn(ICON_SIZES.inline, "mt-0.5 shrink-0")}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          {locked ? (
            <>
              <AlertTitle>{capitalize(name)} usage limit reached</AlertTitle>
              <AlertDescription>
                You can send again {resets}.{" "}
                <Link
                  className="underline underline-offset-2"
                  href={USAGE_PAGE_HREF}
                >
                  View usage
                </Link>
              </AlertDescription>
            </>
          ) : (
            <AlertDescription>
              You&apos;ve used {percentUsed(details.used, details.limit)}% of
              your {name} allowance. It resets {resets}.{" "}
              <Link
                className="underline underline-offset-2"
                href={USAGE_PAGE_HREF}
              >
                View usage
              </Link>
            </AlertDescription>
          )}
        </div>
      </div>
    </Alert>
  );
}
