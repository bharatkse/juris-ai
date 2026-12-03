import { describe, expect, it } from "vitest";

import {
  filterDocuments,
  formatBytes,
  sortDocuments,
} from "@/features/documents/format";
import type { LibraryDocument } from "@/features/documents/types";

const documents: LibraryDocument[] = [
  {
    id: "b",
    name: "Brief.pdf",
    mime: "application/pdf",
    size: 2048,
    created_at: "2026-09-02T00:00:00Z",
  },
  {
    id: "a",
    name: "Act.pdf",
    mime: "application/pdf",
    size: 512,
    created_at: "2026-09-10T00:00:00Z",
  },
];

describe("library formatting", () => {
  it("filters by name and sorts by recent or name", () => {
    expect(filterDocuments(documents, "act").map((item) => item.id)).toEqual([
      "a",
    ]);
    expect(sortDocuments(documents, "name").map((item) => item.id)).toEqual([
      "a",
      "b",
    ]);
    expect(sortDocuments(documents, "recent").map((item) => item.id)).toEqual([
      "a",
      "b",
    ]);
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
  });
});
