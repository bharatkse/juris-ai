import type { LibraryDocument } from "@/features/documents/types";

export type ThumbnailSource = "remote" | "pdf" | "placeholder";

export function documentVersion(
  document: Pick<LibraryDocument, "id" | "version" | "created_at">,
): string {
  return document.version || document.created_at || document.id;
}

export function thumbnailCacheKey(id: string, version: string): string {
  return `${id}:${version}`;
}

export function chooseThumbnailSource(
  document: Pick<LibraryDocument, "name" | "mime" | "thumbnail_url">,
): ThumbnailSource {
  if (document.thumbnail_url) return "remote";
  const name = document.name.toLowerCase();
  if (document.mime === "application/pdf" || name.endsWith(".pdf"))
    return "pdf";
  return "placeholder";
}
