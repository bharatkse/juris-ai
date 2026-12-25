"use client";

import Link from "next/link";

import {
  formatResetTime,
  formatTokens,
  percentUsed,
} from "@/features/usage/format";
import { useMyUsage } from "@/features/usage/queries";
import type { QueryTokenUsage, QuotaMeter } from "@/features/usage/types";
import { cn } from "@/lib/utils";

function Meter({
  id,
  label,
  meter,
}: {
  id: string;
  label: string;
  meter: QuotaMeter;
}) {
  const percent = percentUsed(meter.used, meter.limit);
  return (
    <div className="border-b border-border py-4 last:border-b-0">
      <div className="flex items-baseline justify-between gap-4">
        <p id={id} className="text-body font-medium text-foreground">
          {label}
        </p>
        <p className="text-body text-muted-foreground">
          {meter.limit === null || meter.limit === undefined
            ? `${formatTokens(meter.used)} tokens · Unlimited`
            : `${formatTokens(meter.used)} of ${formatTokens(meter.limit)} tokens`}
        </p>
      </div>
      {percent !== null ? (
        <div
          role="progressbar"
          aria-labelledby={id}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          aria-valuetext={`${percent}% used`}
          className="mt-2 h-2 overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn(
              "h-full rounded-full transition-[width]",
              percent >= 100
                ? "bg-danger"
                : percent >= 80
                  ? "bg-primary"
                  : "bg-info",
            )}
            style={{ width: `${percent}%` }}
          />
        </div>
      ) : null}
      <p className="mt-2 text-caption text-muted-foreground">
        Resets {formatResetTime(meter.resets_at)}
      </p>
    </div>
  );
}

function queryTime(iso: string): string {
  const time = new Date(iso);
  if (!Number.isFinite(time.getTime())) return "";
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(time);
}

function TodayQueries({
  queries,
  total,
}: {
  queries: QueryTokenUsage[];
  total: number;
}) {
  if (queries.length === 0) {
    return (
      <p className="py-6 text-body text-muted-foreground">
        No questions asked today.
      </p>
    );
  }
  return (
    <div
      className="max-h-96 overflow-auto py-2"
      data-scroll-table=""
      role="region"
      aria-label="Today's questions"
      tabIndex={0}
    >
      <table className="w-full text-left text-body">
        <caption className="sr-only">
          Today&apos;s questions and their tokens
        </caption>
        <thead className="text-caption text-muted-foreground">
          <tr>
            <th scope="col" className="py-2 pr-4 font-medium">
              Time
            </th>
            <th scope="col" className="py-2 pr-4 font-medium">
              Counted tokens
            </th>
            <th scope="col" className="py-2 pr-4 font-medium">
              All tokens
            </th>
            <th scope="col" className="py-2 font-medium">
              Conversation
            </th>
          </tr>
        </thead>
        <tbody>
          {queries.map((query) => (
            <tr key={query.request_id} className="border-t border-border">
              <td className="py-2 pr-4">{queryTime(query.created_at)}</td>
              <td className="py-2 pr-4">{formatTokens(query.quota_tokens)}</td>
              <td className="py-2 pr-4">{formatTokens(query.total_tokens)}</td>
              <td className="py-2">
                {query.conversation_id ? (
                  <Link
                    className="underline underline-offset-2"
                    href={`/app/c/${encodeURIComponent(query.conversation_id)}`}
                  >
                    Open
                  </Link>
                ) : (
                  <span className="text-muted-foreground">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {total > queries.length ? (
        <p className="pt-2 text-caption text-muted-foreground">
          Showing the latest {queries.length} of {total} questions today.
        </p>
      ) : null}
    </div>
  );
}

/** Loading and error states shared by the Usage tabs; the data otherwise. */
function useUsageData() {
  const usage = useMyUsage();
  if (usage.isPending) {
    return {
      fallback: <p className="text-body text-muted-foreground">Loading…</p>,
    };
  }
  if (usage.isError) {
    return {
      fallback: (
        <p role="alert" className="text-body text-danger">
          Your usage could not be loaded. Try again shortly.
        </p>
      ),
    };
  }
  return { data: usage.data };
}

/** Usage → Overview: the daily and weekly meters. */
export function UsageLimits() {
  const { data, fallback } = useUsageData();
  if (!data) return fallback;
  return (
    <section aria-labelledby="usage-limits" className="space-y-3">
      <div>
        <h2 id="usage-limits" className="text-h2 font-semibold">
          Your limits
        </h2>
        <p className="mt-1 text-body text-muted-foreground">
          Answers from hosted models count toward these limits. Each one starts
          over at the time shown.
        </p>
      </div>
      <div className="rounded-lg border border-border bg-surface px-4">
        <Meter id="usage-meter-daily" label="Today" meter={data.daily} />
        <Meter id="usage-meter-weekly" label="This week" meter={data.weekly} />
      </div>
    </section>
  );
}

/** Usage → Today: today's questions, the table scrolling in its own box. */
export function TodayQuestions() {
  const { data, fallback } = useUsageData();
  if (!data) return fallback;
  return (
    <section aria-labelledby="usage-today" className="space-y-3">
      <h2 id="usage-today" className="text-h2 font-semibold">
        Today&apos;s questions
      </h2>
      <div className="rounded-lg border border-border bg-surface px-4">
        <TodayQueries
          queries={data.today_queries}
          total={data.today_query_count}
        />
      </div>
    </section>
  );
}
