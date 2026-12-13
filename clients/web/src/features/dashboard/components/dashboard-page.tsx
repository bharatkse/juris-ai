"use client";

import Link from "next/link";
import { useId, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";

import { NavIcon } from "@/components/layout/nav-item";
import { Button, buttonVariants } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { InfoTip } from "@/components/ui/info-tip";
import { COPY } from "@/constants/copy";
import { Skeleton } from "@/components/ui/skeleton";
import { ICON_SIZES, ICON_STROKE, ICONS } from "@/config/navigation";
import {
  activityByDay,
  ACTIVITY_DAYS,
  DASHBOARD_MATTER_LIMIT,
  DASHBOARD_RECENT_LIMIT,
  sortByUpdated,
} from "@/features/dashboard/activity";
import {
  flattenConversations,
  formatRelativeTime,
  isListedConversation,
  useConversations,
} from "@/features/conversations/queries";
import {
  useMatterPersistence,
  useMatters,
} from "@/features/matters/queries";
import { displayTitle, useConversationTitles } from "@/features/titles/queries";
import { cn } from "@/lib/utils";

export function DashboardPage() {
  const conversations = useConversations();
  const titles = useConversationTitles();
  const matters = useMatters();
  const matterPersistence = useMatterPersistence();

  const chats = sortByUpdated(
    flattenConversations(conversations.data).filter(isListedConversation),
  );
  const matterList = sortByUpdated(matters.data ?? []);
  const activity = activityByDay(chats);
  const partial = conversations.hasNextPage === true;

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-5xl px-4 py-8 sm:px-8">
        <h1 className="text-h1 font-semibold">Dashboard</h1>
        <p className="mt-2 text-body text-muted-foreground">
          Your recent chats, matters and activity.
        </p>

        <div className="mt-8 grid gap-6 lg:grid-cols-2">
          <DashboardSection
            title="Recent conversations"
            action={
              <Link
                href="/app"
                className={buttonVariants({ variant: "ghost", size: "sm" })}
              >
                New chat
              </Link>
            }
          >
            {conversations.isPending ? (
              <RowSkeletons label="Loading conversations" />
            ) : conversations.isError ? (
              <SectionError
                message="Could not load conversations."
                onRetry={() => void conversations.refetch()}
              />
            ) : chats.length === 0 ? (
              <SectionEmpty
                icon={ICONS.conversation}
                title="No conversations yet"
                body="Questions you ask appear here."
                action={{ href: "/app", label: "Start a chat" }}
              />
            ) : (
              <ul className="divide-y divide-border">
                {chats.slice(0, DASHBOARD_RECENT_LIMIT).map((chat) => {
                  const title = displayTitle(chat.id, chat.title, titles.data);
                  return (
                    <li key={chat.id}>
                      <Link
                        href={`/app/c/${encodeURIComponent(chat.id)}`}
                        className="flex min-w-0 items-center gap-3 px-4 py-3 outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                      >
                        <NavIcon icon={ICONS.conversation} size="inline" />
                        <span className="min-w-0 flex-1 truncate text-body" title={title}>
                          {title}
                        </span>
                        <time
                          dateTime={chat.updated_at}
                          className="shrink-0 text-caption text-muted-foreground"
                        >
                          {formatRelativeTime(chat.updated_at)}
                        </time>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
          </DashboardSection>

          <DashboardSection
            title="Matters"
            info={
              matterPersistence === "local" ? (
                <InfoTip
                  label="Where matters are stored"
                  text={COPY.matterStorage}
                />
              ) : null
            }
            action={
              <Link
                href="/matters"
                className={buttonVariants({ variant: "ghost", size: "sm" })}
              >
                All matters
              </Link>
            }
          >
            {matters.isPending ? (
              <RowSkeletons label="Loading matters" />
            ) : matters.isError ? (
              <SectionError
                message="Could not load matters."
                onRetry={() => void matters.refetch()}
              />
            ) : matterList.length === 0 ? (
              <SectionEmpty
                icon={ICONS.matters}
                title="No matters yet"
                body="Group chats, instructions and documents in a matter."
                action={{ href: "/matters", label: "Go to matters" }}
              />
            ) : (
              <ul className="divide-y divide-border">
                {matterList.slice(0, DASHBOARD_MATTER_LIMIT).map((matter) => (
                  <li key={matter.id}>
                    <Link
                      href={`/matters/${encodeURIComponent(matter.id)}`}
                      className="flex min-w-0 items-center gap-3 px-4 py-3 outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                    >
                      <NavIcon icon={ICONS.matters} size="inline" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-body" title={matter.name}>
                          {matter.name}
                        </span>
                        <span className="block text-caption text-muted-foreground">
                          {countLabel(matter.conversation_ids.length, "chat")} ·{" "}
                          {countLabel(matter.document_ids.length, "document")}
                        </span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </DashboardSection>

          <DashboardSection
            title="Recent activity"
            className="lg:col-span-2"
            hint={
              <p className="text-caption text-muted-foreground">
                Chats by the day they were last active, past {ACTIVITY_DAYS}{" "}
                days.
                {partial
                  ? ` Based on your ${chats.length} most recent chats.`
                  : null}
              </p>
            }
          >
            {conversations.isPending ? (
              <RowSkeletons label="Loading activity" />
            ) : conversations.isError ? (
              <SectionError
                message="Could not load activity."
                onRetry={() => void conversations.refetch()}
              />
            ) : activity.every((day) => day.count === 0) ? (
              <SectionEmpty
                icon={ICONS.usage}
                title="No activity this week"
                body={`Chats you use in the past ${ACTIVITY_DAYS} days appear here.`}
              />
            ) : (
              <ActivityBars days={activity} />
            )}
          </DashboardSection>
        </div>
      </div>
    </div>
  );
}

function countLabel(count: number, noun: string): string {
  return `${count} ${count === 1 ? noun : `${noun}s`}`;
}

function DashboardSection({
  title,
  info,
  hint,
  action,
  className,
  children,
}: {
  title: string;
  /** Inline next to the title (an InfoTip). */
  info?: ReactNode;
  /** Below the title. */
  hint?: ReactNode;
  action?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section
      aria-labelledby={id}
      className={cn(
        "min-w-0 overflow-hidden rounded-lg border border-border bg-surface",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-1">
            <h2 id={id} className="text-h2 font-semibold">
              {title}
            </h2>
            {info}
          </div>
          {hint}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

function RowSkeletons({ label }: { label: string }) {
  return (
    <div className="space-y-3 p-4" aria-busy="true" aria-label={label}>
      {Array.from({ length: 4 }, (_, index) => (
        <Skeleton key={index} className="h-6" />
      ))}
    </div>
  );
}

function SectionEmpty({
  icon,
  title,
  body,
  action,
}: {
  icon: (typeof ICONS)[keyof typeof ICONS];
  title: string;
  body: string;
  action?: { href: string; label: string };
}) {
  return (
    <EmptyState
      icon={icon}
      title={title}
      body={body}
      action={
        action ? (
          <Link
            href={action.href}
            className={buttonVariants({ variant: "outline", size: "sm" })}
          >
            {action.label}
          </Link>
        ) : null
      }
    />
  );
}

function SectionError({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div role="alert" className="flex flex-col items-center px-4 py-8 text-center">
      <p className="text-body">{message}</p>
      <Button type="button" variant="outline" size="sm" className="mt-3" onClick={onRetry}>
        <RefreshCw
          className={ICON_SIZES.inline}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
        Retry
      </Button>
    </div>
  );
}

function ActivityBars({ days }: { days: ReturnType<typeof activityByDay> }) {
  const max = Math.max(1, ...days.map((day) => day.count));
  return (
    <ol className="space-y-2 p-4" aria-label="Chats last active per day">
      {days.map((day) => (
        <li
          key={day.start}
          className="grid grid-cols-[minmax(0,7rem)_minmax(0,1fr)_3.5rem] items-center gap-3"
          title={`${day.label}: ${countLabel(day.count, "chat")}`}
        >
          <span className="truncate text-caption text-muted-foreground">
            {day.label}
          </span>
          <span className="h-2 rounded-full bg-muted" aria-hidden="true">
            {day.count > 0 ? (
              <span
                className="block h-full rounded-full bg-primary"
                style={{ width: `${(day.count / max) * 100}%` }}
              />
            ) : null}
          </span>
          <span className="text-right text-caption tabular-nums text-foreground">
            {countLabel(day.count, "chat")}
          </span>
        </li>
      ))}
    </ol>
  );
}
