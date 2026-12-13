// @vitest-environment jsdom

import { afterEach, describe, expect, it } from "vitest";

import { createLocalMatterRepository } from "@/features/matters/adapters/local";
import { userStoreKey } from "@/lib/local-store";

const matter = {
  id: "m1",
  name: "Tenancy dispute",
  description: "",
  instructions: "",
  conversation_ids: [],
  document_ids: [],
  created_at: "2026-09-15T10:00:00Z",
  updated_at: "2026-09-15T10:00:00Z",
};

afterEach(() => window.localStorage.clear());

describe("local matters: data saved as projects", () => {
  it("moves the projects key to matters on first read", async () => {
    const legacy = JSON.stringify({ version: 1, data: [matter] });
    window.localStorage.setItem(userStoreKey("u1", "projects"), legacy);

    const repo = createLocalMatterRepository("u1");
    expect(await repo.list()).toEqual([matter]);
    expect(window.localStorage.getItem(userStoreKey("u1", "matters"))).toBe(
      legacy,
    );
    expect(
      window.localStorage.getItem(userStoreKey("u1", "projects")),
    ).toBeNull();
  });

  it("keeps existing matters data and drops the stale projects key", async () => {
    const current = JSON.stringify({ version: 1, data: [matter] });
    window.localStorage.setItem(userStoreKey("u1", "matters"), current);
    window.localStorage.setItem(
      userStoreKey("u1", "projects"),
      JSON.stringify({ version: 1, data: [] }),
    );

    expect(await createLocalMatterRepository("u1").list()).toEqual([matter]);
    expect(
      window.localStorage.getItem(userStoreKey("u1", "projects")),
    ).toBeNull();
  });
});
