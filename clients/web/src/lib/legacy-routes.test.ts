import { describe, expect, it } from "vitest";

import { renameLegacyMatterPath } from "@/lib/legacy-routes";

describe("renameLegacyMatterPath", () => {
  it("maps /projects paths to /matters", () => {
    expect(renameLegacyMatterPath("/projects")).toBe("/matters");
    expect(renameLegacyMatterPath("/projects/p1")).toBe("/matters/p1");
    expect(renameLegacyMatterPath("/projects?tab=1")).toBe("/matters?tab=1");
    expect(renameLegacyMatterPath("/projects#top")).toBe("/matters#top");
  });

  it("leaves other paths alone", () => {
    expect(renameLegacyMatterPath("/projectsx")).toBe("/projectsx");
    expect(renameLegacyMatterPath("/app/projects")).toBe("/app/projects");
    expect(renameLegacyMatterPath("/matters/m1")).toBe("/matters/m1");
  });
});
