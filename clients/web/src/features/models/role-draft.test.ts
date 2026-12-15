import { describe, expect, it } from "vitest";

import type { ProviderModels } from "@/features/models/api";
import {
  draftFrom,
  sameDraft,
  toRequest,
  withModel,
  withProvider,
} from "@/features/models/role-draft";

const PROVIDERS: ProviderModels[] = [
  {
    provider: "groq",
    configured: true,
    models: [
      { id: "llama-a", reasoning: false, supports_reasoning_effort: false },
      { id: "gpt-oss", reasoning: true, supports_reasoning_effort: true },
    ],
  },
  {
    provider: "xai",
    configured: true,
    models: [
      { id: "grok-4.7", reasoning: true, supports_reasoning_effort: false },
    ],
  },
];

describe("role drafts", () => {
  it("round-trips a role into the request the server expects", () => {
    const draft = draftFrom({
      provider: "groq",
      model: "gpt-oss",
      temperature: 0.2,
      max_tokens: null,
      reasoning_effort: "high",
    });

    expect(toRequest(draft, 4)).toEqual({
      body: {
        provider: "groq",
        model: "gpt-oss",
        temperature: 0.2,
        max_tokens: null,
        reasoning_effort: "high",
        version: 4,
      },
    });
  });

  it("moves to another provider's first model and drops an effort it can't take", () => {
    const draft = draftFrom({
      provider: "groq",
      model: "gpt-oss",
      reasoning_effort: "low",
    });

    const moved = withProvider(draft, PROVIDERS, "xai");

    expect(moved).toMatchObject({
      provider: "xai",
      model: "grok-4.7",
      reasoningEffort: "",
    });
  });

  it("keeps the effort for a model that takes one", () => {
    const draft = {
      ...draftFrom({ provider: "groq", model: "llama-a" }),
      reasoningEffort: "" as const,
    };
    expect(
      withModel({ ...draft, reasoningEffort: "medium" }, PROVIDERS, "gpt-oss")
        .reasoningEffort,
    ).toBe("medium");
    expect(
      withModel({ ...draft, reasoningEffort: "medium" }, PROVIDERS, "llama-a")
        .reasoningEffort,
    ).toBe("");
  });

  it("checks temperature and output cap before sending", () => {
    const draft = draftFrom({ provider: "groq", model: "llama-a" });

    expect(toRequest({ ...draft, temperature: "3" }, 0)).toEqual({
      problems: { temperature: expect.any(String) },
    });
    expect(toRequest({ ...draft, maxTokens: "1.5" }, 0)).toEqual({
      problems: { maxTokens: expect.any(String) },
    });
    expect(toRequest({ ...draft, model: "" }, 0)).toEqual({
      problems: { model: expect.any(String) },
    });
    expect(
      toRequest({ ...draft, temperature: " ", maxTokens: "" }, 0),
    ).toMatchObject({
      body: { temperature: null, max_tokens: null },
    });
  });

  it("treats whitespace-only edits as no change", () => {
    const draft = draftFrom({
      provider: "groq",
      model: "llama-a",
      temperature: 1,
    });
    expect(sameDraft(draft, { ...draft, temperature: " 1 " })).toBe(true);
    expect(sameDraft(draft, { ...draft, model: "gpt-oss" })).toBe(false);
  });
});
