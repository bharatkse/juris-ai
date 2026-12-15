/**
 * The composer's view of the user's quota: which window, if any, locks
 * sending or warrants a warning. The server counts tokens a moment after a
 * turn ends, so a turn's own `usage_warning` (or a 429's details) is merged
 * into the cached meters instead of waiting for a refetch.
 */
import type { UsageLimitDetails } from "@/lib/api/errors";
import type {
  MyTokenUsage,
  QuotaMeter,
  QuotaWindow,
  UsageWarning,
} from "@/features/usage/types";

/** The share of a window at which the composer starts warning. */
export const WARNING_RATIO = 0.8;

const WINDOWS: readonly QuotaWindow[] = ["daily", "weekly"];

export interface WindowStatus {
  window: QuotaWindow;
  used: number;
  limit: number;
  resetsAt: string;
}

export interface ComposerUsage {
  /** A used-up window: sending is locked until it resets. */
  locked: WindowStatus | null;
  /** The window most used relative to its limit, at 80% or more. */
  warning: WindowStatus | null;
}

function status(window: QuotaWindow, meter: QuotaMeter): WindowStatus | null {
  if (meter.limit === null || meter.limit === undefined) return null;
  return {
    window,
    used: meter.used,
    limit: meter.limit,
    resetsAt: meter.resets_at,
  };
}

/** Windows whose reset time has passed no longer count. */
export function composerUsage(
  usage: MyTokenUsage | undefined,
  now: number = Date.now(),
): ComposerUsage {
  if (usage === undefined) return { locked: null, warning: null };
  const windows = WINDOWS.map((window) => status(window, usage[window])).filter(
    (item): item is WindowStatus =>
      item !== null && Date.parse(item.resetsAt) > now,
  );
  // Of several used-up windows, the one that resets last is what locks.
  const locked = windows
    .filter((item) => item.used >= item.limit)
    .sort((a, b) => Date.parse(b.resetsAt) - Date.parse(a.resetsAt))[0];
  const warning = windows
    .filter((item) => item.used >= item.limit * WARNING_RATIO)
    .sort((a, b) => b.used / b.limit - a.used / a.limit)[0];
  return { locked: locked ?? null, warning: warning ?? null };
}

function mergeMeter(meter: QuotaMeter, update: WindowStatus): QuotaMeter {
  const updateReset = Date.parse(update.resetsAt);
  const meterReset = Date.parse(meter.resets_at);
  // A later reset time is a new window: the cached count belongs to the old one.
  const used =
    updateReset > meterReset ? update.used : Math.max(meter.used, update.used);
  return {
    used,
    limit: update.limit,
    resets_at: updateReset > meterReset ? update.resetsAt : meter.resets_at,
  };
}

export function mergeWindowStatus(
  usage: MyTokenUsage,
  update: WindowStatus,
): MyTokenUsage {
  return {
    ...usage,
    [update.window]: mergeMeter(usage[update.window], update),
  };
}

export function fromUsageWarning(warning: UsageWarning): WindowStatus {
  return {
    window: warning.quota_window,
    used: warning.used,
    limit: warning.limit,
    resetsAt: warning.resets_at,
  };
}

export function fromUsageLimit(details: UsageLimitDetails): WindowStatus {
  return {
    window: details.quotaWindow,
    used: details.used,
    limit: details.limit,
    resetsAt: details.resetsAt,
  };
}
