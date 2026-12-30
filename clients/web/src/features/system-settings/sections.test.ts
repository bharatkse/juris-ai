import { describe, expect, it } from "vitest";

import { ragAvailable } from "@/features/capabilities/queries";
import { visibleSettingsNav } from "@/features/settings/nav";

import { SECTIONS, SYSTEM_TABS, labelFor, needsConfirmation } from "./sections";

describe("system settings sections", () => {
  it("covers every runtime setting the API exposes, once", () => {
    const keys = SECTIONS.flatMap((section) => section.keys);
    expect(new Set(keys).size).toBe(keys.length);
    expect(keys).toEqual(
      expect.arrayContaining([
        "rag.enabled",
        "routing.provider",
        "routing.local_fallback_to_remote",
        "llm.local.base_url",
        "llm.local.model",
        "planner.timeout_s",
      ]),
    );
    for (const key of keys) expect(labelFor(key)).not.toBe(key);
  });

  it("asks before turning RAG off or switching routing, not otherwise", () => {
    expect(needsConfirmation("rag.enabled", false)).toBe(true);
    expect(needsConfirmation("rag.enabled", true)).toBe(false);
    expect(needsConfirmation("routing.provider", "local")).toBe(true);
    expect(needsConfirmation("planner.timeout_s", 30)).toBe(false);
  });
});

describe("feature gating", () => {
  it("shows RAG UI only while RAG is enabled (and before capabilities load)", () => {
    const base = {
      routing_provider: "default" as const,
      answer_provider: "groq" as const,
      memory: true,
      can_manage_settings: false,
      llm_user_overrides: false,
      conversation_purge_days: 30,
    };
    expect(ragAvailable(undefined)).toBe(true);
    expect(ragAvailable({ ...base, rag: "enabled" })).toBe(true);
    expect(ragAvailable({ ...base, rag: "disabled" })).toBe(false);
    expect(ragAvailable({ ...base, rag: "initializing" })).toBe(false);
  });

  it("lists the System page only for users who can manage settings", () => {
    const ids = (manageSettings?: boolean) =>
      visibleSettingsNav({ admin: false, permissions: false, manageSettings }).map(
        (item) => item.id,
      );
    expect(ids()).not.toContain("system");
    expect(ids(false)).not.toContain("system");
    expect(ids(true)).toContain("system");
  });
});

describe("system settings tabs", () => {
  it("puts every section in exactly one tab", () => {
    const placed = SYSTEM_TABS.flatMap((tab) => tab.sections);
    expect(new Set(placed).size).toBe(placed.length);
    expect([...placed].sort()).toEqual(SECTIONS.map((section) => section.id).sort());
  });
});
