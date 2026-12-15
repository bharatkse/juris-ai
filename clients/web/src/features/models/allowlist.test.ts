import { describe, expect, it } from "vitest";

import {
  allowed,
  countAllowed,
  everything,
  isAllowlist,
  normalized,
  toggled,
} from "@/features/models/allowlist";
import type { ProviderModels } from "@/features/models/api";

const CATALOG: ProviderModels[] = [
  {
    provider: "groq",
    configured: true,
    models: [
      { id: "a", reasoning: false, supports_reasoning_effort: false },
      { id: "b", reasoning: false, supports_reasoning_effort: false },
    ],
  },
  {
    provider: "xai",
    configured: false,
    models: [{ id: "grok", reasoning: true, supports_reasoning_effort: false }],
  },
];

describe("allowed models", () => {
  it("null allows every model", () => {
    expect(allowed(null, "xai", "anything")).toBe(true);
    expect(allowed({ groq: ["a"] }, "groq", "b")).toBe(false);
    expect(allowed({ groq: ["a"] }, "groq", "a")).toBe(true);
  });

  it("toggles one model without touching the rest", () => {
    const on = toggled({ groq: ["a"] }, "xai", "grok", true);
    expect(on).toEqual({ groq: ["a"], xai: ["grok"] });
    expect(toggled(on, "groq", "a", false)).toEqual({
      groq: [],
      xai: ["grok"],
    });
    expect(toggled(on, "groq", "a", true)).toEqual(on);
  });

  it("saves catalog models only, in catalog order, without empty providers", () => {
    expect(normalized({ groq: ["b", "gone", "a"], xai: [] }, CATALOG)).toEqual({
      groq: ["a", "b"],
    });
  });

  it("starts from every catalog model", () => {
    const all = everything(CATALOG);
    expect(all).toEqual({ groq: ["a", "b"], xai: ["grok"] });
    expect(countAllowed(all)).toBe(3);
  });

  it("recognises a stored list", () => {
    expect(isAllowlist({ groq: ["a"] })).toBe(true);
    expect(isAllowlist(null)).toBe(false);
    expect(isAllowlist(["a"])).toBe(false);
    expect(isAllowlist({ groq: [1] })).toBe(false);
  });
});
