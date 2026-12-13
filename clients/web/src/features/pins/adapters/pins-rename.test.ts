// @vitest-environment jsdom

import { afterEach, describe, expect, it } from "vitest";

import { fromWire, toWire } from "@/features/pins/adapters/http";
import { createLocalPinRepository } from "@/features/pins/adapters/local";
import { userStoreKey } from "@/lib/local-store";

afterEach(() => window.localStorage.clear());

describe("pins after the Projects -> Matters rename", () => {
  it("migrates stored v1 project pins to matter pins", async () => {
    const key = userStoreKey("u1", "pins");
    window.localStorage.setItem(
      key,
      JSON.stringify({
        version: 1,
        data: [
          { type: "project", id: "p1" },
          { type: "conversation", id: "c1" },
        ],
      }),
    );

    expect(await createLocalPinRepository("u1").list()).toEqual([
      { type: "matter", id: "p1" },
      { type: "conversation", id: "c1" },
    ]);
    expect(JSON.parse(window.localStorage.getItem(key) ?? "{}").version).toBe(
      2,
    );
  });

  it("keeps the API's project type on the wire", () => {
    expect(toWire({ type: "matter", id: "m1" })).toEqual({
      type: "project",
      id: "m1",
    });
    expect(fromWire({ type: "project", id: "m1" })).toEqual({
      type: "matter",
      id: "m1",
    });
    expect(toWire({ type: "conversation", id: "c1" })).toEqual({
      type: "conversation",
      id: "c1",
    });
  });
});
