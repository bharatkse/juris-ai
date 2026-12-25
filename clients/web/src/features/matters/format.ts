import type { Matter } from "@/features/matters/types";

export type MatterSort = "activity" | "name" | "created";

export const MATTER_SORTS: readonly { value: MatterSort; label: string }[] = [
  { value: "activity", label: "Recent activity" },
  { value: "name", label: "Name" },
  { value: "created", label: "Created" },
];

function time(iso: string): number {
  const value = new Date(iso).getTime();
  return Number.isFinite(value) ? value : 0;
}

/** Matters whose name or description contains the search, in `sort` order. */
export function listMatters(
  matters: readonly Matter[],
  search: string,
  sort: MatterSort,
): Matter[] {
  const query = search.trim().toLocaleLowerCase();
  const next = query
    ? matters.filter((matter) =>
        `${matter.name}\n${matter.description}`
          .toLocaleLowerCase()
          .includes(query),
      )
    : [...matters];
  if (sort === "name") {
    return next.sort((left, right) =>
      left.name.localeCompare(right.name, undefined, { sensitivity: "base" }),
    );
  }
  const key = sort === "created" ? "created_at" : "updated_at";
  return next.sort((left, right) => time(right[key]) - time(left[key]));
}
