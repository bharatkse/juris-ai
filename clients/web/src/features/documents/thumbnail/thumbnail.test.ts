import { describe, expect, it } from "vitest";

import { createMemoryThumbnailCache } from "@/features/documents/thumbnail/cache";
import { createTaskQueue } from "@/features/documents/thumbnail/queue";
import {
  chooseThumbnailSource,
  documentVersion,
  thumbnailCacheKey,
} from "@/features/documents/thumbnail/source";

describe("thumbnail source and cache", () => {
  it("prefers an API thumbnail, then a PDF, then a placeholder", () => {
    expect(
      chooseThumbnailSource({
        name: "Act.pdf",
        mime: "application/pdf",
        thumbnail_url: "/api/backend/documents/1/thumbnail",
      }),
    ).toBe("remote");
    expect(
      chooseThumbnailSource({
        name: "Act.pdf",
        mime: "application/pdf",
        thumbnail_url: null,
      }),
    ).toBe("pdf");
    expect(
      chooseThumbnailSource({
        name: "Notes.txt",
        mime: "text/plain",
      }),
    ).toBe("placeholder");
  });

  it("keys the cache by document id and version", async () => {
    const version = documentVersion({
      id: "doc",
      created_at: "2026-09-01T00:00:00Z",
      version: "3",
    });
    const key = thumbnailCacheKey("doc", version);
    expect(key).toBe("doc:3");
    const cache = createMemoryThumbnailCache();
    expect(await cache.get(key)).toBeNull();
    const blob = new Blob(["thumb"], { type: "image/webp" });
    await cache.set(key, blob);
    expect(await cache.get(key)).toBe(blob);
    expect(await cache.get("doc:2")).toBeNull();
  });

  it("runs at most two thumbnail jobs at once", async () => {
    const queue = createTaskQueue(2);
    let running = 0;
    let peak = 0;
    const gates: Array<() => void> = [];
    const jobs = Array.from({ length: 5 }, () =>
      queue.run(
        () =>
          new Promise<void>((resolve) => {
            running += 1;
            peak = Math.max(peak, running);
            gates.push(() => {
              running -= 1;
              resolve();
            });
          }),
      ),
    );
    await Promise.resolve();
    expect(peak).toBe(2);
    expect(queue.active).toBe(2);
    expect(queue.pending).toBe(3);
    while (gates.length > 0) {
      gates.shift()?.();
      await Promise.resolve();
    }
    await Promise.all(jobs);
    expect(queue.active).toBe(0);
  });
});
