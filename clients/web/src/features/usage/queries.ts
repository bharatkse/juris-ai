"use client";

import { useEffect } from "react";
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import {
  getMyUsage,
  getQuotaSettings,
  listUserUsage,
  resetUserUsage,
  updateQuotaSettings,
  type UserUsageQuery,
} from "@/features/usage/api";
import {
  composerUsage,
  fromUsageLimit,
  fromUsageWarning,
  mergeWindowStatus,
  type ComposerUsage,
  type WindowStatus,
} from "@/features/usage/meters";
import type { MyTokenUsage, UsageWarning } from "@/features/usage/types";
import { ApiError } from "@/lib/api/errors";

export const usageKeys = {
  all: ["usage"] as const,
  mine: () => [...usageKeys.all, "me"] as const,
  users: (query: UserUsageQuery) => [...usageKeys.all, "users", query] as const,
  quotaSettings: () => [...usageKeys.all, "quota-settings"] as const,
};

/** The server records a turn's tokens just after the turn ends. */
const COUNTER_SETTLE_MS = 2_000;
/** setTimeout's ceiling (~24.8 days); a reset is at most a week away. */
const MAX_TIMER_MS = 2 ** 31 - 1;
/** While locked, how often to ask whether an admin raised the limit. */
export const LOCKED_REFETCH_MS = 60_000;

function isLocked(query: { state: { data?: MyTokenUsage } }): boolean {
  return composerUsage(query.state.data).locked !== null;
}

const myUsageQuery = {
  queryKey: usageKeys.mine(),
  queryFn: ({ signal }: { signal: AbortSignal }) => getMyUsage(signal),
  staleTime: 60_000,
};

export function useMyUsage() {
  return useQuery(myUsageQuery);
}

/**
 * The composer's view of `/me/usage`. While locked it refetches every
 * minute and on window focus, so a raised limit or a new override unlocks
 * without waiting for the reset: the server decides, the client clock only
 * drives the countdown text.
 */
function useComposerMyUsage() {
  return useQuery({
    ...myUsageQuery,
    refetchInterval: (query) => (isLocked(query) ? LOCKED_REFETCH_MS : false),
    refetchOnWindowFocus: (query) => (isLocked(query) ? "always" : false),
  });
}

function mergeIntoMine(queryClient: QueryClient, update: WindowStatus) {
  const current = queryClient.getQueryData<MyTokenUsage>(usageKeys.mine());
  if (current === undefined) {
    void queryClient.invalidateQueries({ queryKey: usageKeys.mine() });
    return;
  }
  queryClient.setQueryData<MyTokenUsage>(
    usageKeys.mine(),
    mergeWindowStatus(current, update),
  );
}

/**
 * After a turn: merge its warning (if any) at once, then refetch once the
 * server's counters have caught up, for the other window and today's list.
 */
export function recordTurnUsage(
  queryClient: QueryClient,
  warning: UsageWarning | null | undefined,
) {
  if (warning) mergeIntoMine(queryClient, fromUsageWarning(warning));
  window.setTimeout(() => {
    void queryClient.invalidateQueries({ queryKey: usageKeys.mine() });
  }, COUNTER_SETTLE_MS);
}

/** A 429 USAGE_LIMIT_REACHED locks the composer at once. */
export function recordUsageLimit(queryClient: QueryClient, error: unknown) {
  if (error instanceof ApiError && error.usageLimit) {
    mergeIntoMine(queryClient, fromUsageLimit(error.usageLimit));
  }
}

/**
 * What the composer shows: the lock and the warning, recomputed when a
 * window resets (the meters are refetched then) and, while locked, every
 * minute and on window focus.
 */
export function useComposerUsage(): ComposerUsage {
  const queryClient = useQueryClient();
  const { data } = useComposerMyUsage();
  const usage = composerUsage(data);
  const nextReset = usage.locked?.resetsAt ?? usage.warning?.resetsAt;

  useEffect(() => {
    if (!nextReset) return;
    const delay = Math.min(
      MAX_TIMER_MS,
      Math.max(0, Date.parse(nextReset) - Date.now()) + 1_000,
    );
    const timer = window.setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: usageKeys.mine() });
    }, delay);
    return () => window.clearTimeout(timer);
  }, [nextReset, queryClient]);

  return usage;
}

export function useUserUsage(query: UserUsageQuery, enabled = true) {
  return useQuery({
    queryKey: usageKeys.users(query),
    queryFn: ({ signal }) => listUserUsage(query, signal),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useQuotaSettings(enabled = true) {
  return useQuery({
    queryKey: usageKeys.quotaSettings(),
    queryFn: ({ signal }) => getQuotaSettings(signal),
    enabled,
  });
}

export function useUpdateQuotaSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: updateQuotaSettings,
    onSuccess: (settings) => {
      queryClient.setQueryData(usageKeys.quotaSettings(), settings);
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: usageKeys.all });
    },
  });
}

/**
 * Reset a user's usage. Every usage query refetches after, so the table
 * shows the new count, and a composer locked by that quota (the admin's
 * own at once, another user's on its next refetch) unlocks.
 */
export function useResetUserUsage() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: resetUserUsage,
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: usageKeys.all });
    },
  });
}
