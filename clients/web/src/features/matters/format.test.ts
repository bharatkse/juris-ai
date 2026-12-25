import { describe, expect, it } from "vitest";

import { listMatters } from "@/features/matters/format";
import type { Matter } from "@/features/matters/types";

function matter(
  id: string,
  name: string,
  created_at: string,
  updated_at: string,
  description = "",
): Matter {
  return {
    id,
    name,
    description,
    instructions: "",
    conversation_ids: [],
    document_ids: [],
    created_at,
    updated_at,
  };
}

const matters = [
  matter("a", "Tenancy", "2026-09-01T00:00:00Z", "2026-09-20T00:00:00Z"),
  matter(
    "b",
    "appeal",
    "2026-09-05T00:00:00Z",
    "2026-09-06T00:00:00Z",
    "High Court tenancy appeal",
  ),
  matter("c", "Bail", "2026-09-10T00:00:00Z", "2026-09-10T00:00:00Z"),
];

const ids = (list: Matter[]) => list.map((item) => item.id);

describe("listMatters", () => {
  it("sorts by recent activity, name or creation", () => {
    expect(ids(listMatters(matters, "", "activity"))).toEqual(["a", "c", "b"]);
    expect(ids(listMatters(matters, "", "name"))).toEqual(["b", "c", "a"]);
    expect(ids(listMatters(matters, "", "created"))).toEqual(["c", "b", "a"]);
  });

  it("searches the name and the description", () => {
    expect(ids(listMatters(matters, " TENANCY ", "name"))).toEqual(["b", "a"]);
    expect(listMatters(matters, "nothing", "name")).toEqual([]);
  });
});
