import { describe, expect, it } from "vitest";

import { renameLegacyPath } from "@/lib/legacy-routes";

describe("renameLegacyPath", () => {
  it("maps /projects paths to /matters", () => {
    expect(renameLegacyPath("/projects")).toBe("/matters");
    expect(renameLegacyPath("/projects/p1")).toBe("/matters/p1");
    expect(renameLegacyPath("/projects?tab=1")).toBe("/matters?tab=1");
    expect(renameLegacyPath("/projects#top")).toBe("/matters#top");
  });

  it("maps /dashboard to /chambers", () => {
    expect(renameLegacyPath("/dashboard")).toBe("/chambers");
    expect(renameLegacyPath("/dashboard?x=1")).toBe("/chambers?x=1");
  });

  it("leaves other paths alone", () => {
    expect(renameLegacyPath("/projectsx")).toBe("/projectsx");
    expect(renameLegacyPath("/app/projects")).toBe("/app/projects");
    expect(renameLegacyPath("/matters/m1")).toBe("/matters/m1");
    expect(renameLegacyPath("/dashboards")).toBe("/dashboards");
  });
});
