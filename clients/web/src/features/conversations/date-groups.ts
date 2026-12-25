export type DateGroupLabel =
  "Today" | "Yesterday" | "Previous 7 days" | "Older";

export interface DateGroup<T> {
  label: DateGroupLabel;
  items: T[];
}

function localMidnight(time: number): number {
  const date = new Date(time);
  date.setHours(0, 0, 0, 0);
  return date.getTime();
}

function daysBefore(midnight: number, days: number): number {
  const date = new Date(midnight);
  date.setDate(date.getDate() - days);
  return date.getTime();
}

/**
 * Splits a newest-first list into Today, Yesterday, Previous 7 days and
 * Older by local calendar day of `updated_at`, keeping the order inside each
 * group and leaving out empty groups. An unparsable date goes to Older.
 */
export function groupByDate<T extends { updated_at: string }>(
  items: readonly T[],
  now = Date.now(),
): DateGroup<T>[] {
  const today = localMidnight(now);
  const yesterday = daysBefore(today, 1);
  const week = daysBefore(today, 7);
  const groups: DateGroup<T>[] = [
    { label: "Today", items: [] },
    { label: "Yesterday", items: [] },
    { label: "Previous 7 days", items: [] },
    { label: "Older", items: [] },
  ];
  for (const item of items) {
    const time = new Date(item.updated_at).getTime();
    const index = !Number.isFinite(time)
      ? 3
      : time >= today
        ? 0
        : time >= yesterday
          ? 1
          : time >= week
            ? 2
            : 3;
    groups[index].items.push(item);
  }
  return groups.filter((group) => group.items.length > 0);
}
