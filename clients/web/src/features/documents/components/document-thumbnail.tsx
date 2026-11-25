"use client";

import { useEffect, useRef, useState } from "react";

import { NavIcon } from "@/components/layout/nav-item";
import { Skeleton } from "@/components/ui/skeleton";
import { ICONS } from "@/config/navigation";
import { useCurrentUser } from "@/features/auth/use-current-user";
import { getDocumentRepository } from "@/features/documents/repository";
import type { LibraryDocument } from "@/features/documents/types";
import { createIndexedDbThumbnailCache } from "@/features/documents/thumbnail/cache";
import { createTaskQueue } from "@/features/documents/thumbnail/queue";
import { renderPdfThumbnail } from "@/features/documents/thumbnail/render-pdf";
import {
  chooseThumbnailSource,
  documentVersion,
  thumbnailCacheKey,
} from "@/features/documents/thumbnail/source";

const queue = createTaskQueue(2);
const cache = createIndexedDbThumbnailCache();

export function DocumentThumbnail({ document }: { document: LibraryDocument }) {
  const frameRef = useRef<HTMLDivElement>(null);
  const urlRef = useRef<string | null>(null);
  const user = useCurrentUser();
  const source = chooseThumbnailSource(document);
  const [visible, setVisible] = useState(false);
  const [src, setSrc] = useState<string | null>(
    source === "remote" ? (document.thumbnail_url ?? null) : null,
  );
  const [phase, setPhase] = useState<"loading" | "ready" | "fallback">(
    source === "remote"
      ? "ready"
      : source === "placeholder"
        ? "fallback"
        : "loading",
  );

  useEffect(() => {
    const node = frameRef.current;
    if (!node || source !== "pdf") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setVisible(true);
      },
      { rootMargin: "120px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [source]);

  useEffect(() => {
    if (source !== "pdf" || !visible || !user.data?.id) return;
    const userId = user.data.id;
    let cancelled = false;
    setPhase("loading");
    const key = thumbnailCacheKey(document.id, documentVersion(document));
    void queue
      .run(async () => {
        const cached = await cache.get(key);
        if (cached) return cached;
        const file = await getDocumentRepository(userId).content(document.id);
        if (!file) return null;
        const rendered = await renderPdfThumbnail(await file.arrayBuffer());
        await cache.set(key, rendered);
        return rendered;
      })
      .then((blob) => {
        if (cancelled) {
          return;
        }
        if (!blob) {
          setPhase("fallback");
          return;
        }
        if (urlRef.current) URL.revokeObjectURL(urlRef.current);
        const url = URL.createObjectURL(blob);
        urlRef.current = url;
        setSrc(url);
        setPhase("ready");
      })
      .catch(() => {
        if (!cancelled) setPhase("fallback");
      });
    return () => {
      cancelled = true;
      if (urlRef.current) {
        URL.revokeObjectURL(urlRef.current);
        urlRef.current = null;
      }
    };
  }, [document, source, user.data?.id, visible]);

  return (
    <div
      ref={frameRef}
      className="relative aspect-[4/3] overflow-hidden rounded-md border border-border bg-hover"
    >
      {phase === "ready" && src ? (
        // Remote and generated previews are decorative; the card link names the document.
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt="" className="size-full object-cover object-top" />
      ) : phase === "fallback" ? (
        <span className="grid size-full place-items-center text-muted-foreground">
          <NavIcon icon={ICONS.file} />
        </span>
      ) : (
        <Skeleton className="size-full rounded-none" />
      )}
    </div>
  );
}
