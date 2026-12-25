import type { LibraryDocument } from "@/features/documents/types";

export type LibrarySort = "recent" | "name";
export type LibraryLayout = "grid" | "list";

export function fileTypeLabel(mime: string, name: string): string {
  const lower = name.toLowerCase();
  if (mime === "application/pdf" || lower.endsWith(".pdf")) return "PDF";
  if (mime.startsWith("image/")) return "Image";
  if (
    mime.includes("word") ||
    lower.endsWith(".docx") ||
    lower.endsWith(".doc")
  ) {
    return "DOC";
  }
  if (mime.startsWith("text/") || lower.endsWith(".txt")) return "Text";
  const extension = lower.includes(".") ? lower.split(".").pop() : "";
  return extension ? extension.slice(0, 6).toUpperCase() : "File";
}

export function formatBytes(size: number): string {
  if (!Number.isFinite(size) || size < 0) return "";
  if (size < 1024) return `${Math.round(size)} B`;
  if (size < 1024 * 1024) return `${Math.round(size / 1024)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatUploadDate(iso: string): string {
  const timestamp = new Date(iso).getTime();
  if (!Number.isFinite(timestamp)) return "";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(timestamp);
}

export function filterDocuments(
  documents: readonly LibraryDocument[],
  search: string,
): LibraryDocument[] {
  const query = search.trim().toLocaleLowerCase();
  if (!query) return [...documents];
  return documents.filter((document) =>
    document.name.toLocaleLowerCase().includes(query),
  );
}

export function sortDocuments(
  documents: readonly LibraryDocument[],
  sort: LibrarySort,
): LibraryDocument[] {
  const next = [...documents];
  if (sort === "name") {
    next.sort((left, right) =>
      left.name.localeCompare(right.name, undefined, { sensitivity: "base" }),
    );
    return next;
  }
  next.sort(
    (left, right) =>
      new Date(right.created_at).getTime() -
      new Date(left.created_at).getTime(),
  );
  return next;
}

export interface TypeFilter {
  label: string;
  count: number;
}

/** The file types in the library, most common first (the filter chips). */
export function typeFilters(
  documents: readonly LibraryDocument[],
): TypeFilter[] {
  const counts = new Map<string, number>();
  for (const document of documents) {
    const label = fileTypeLabel(document.mime, document.name);
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return [...counts]
    .map(([label, count]) => ({ label, count }))
    .sort(
      (left, right) =>
        right.count - left.count || left.label.localeCompare(right.label),
    );
}

/** `type` null keeps every document. */
export function filterByType(
  documents: readonly LibraryDocument[],
  type: string | null,
): LibraryDocument[] {
  if (!type) return [...documents];
  return documents.filter(
    (document) => fileTypeLabel(document.mime, document.name) === type,
  );
}
