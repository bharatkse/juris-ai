// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { MyRole, MySettings } from "@/features/models/api";
import { RoleSelects } from "@/features/models/components/role-selects";
import { LOCAL_HINT } from "@/features/models/labels";

const LOCAL = {
  provider: "local",
  model: "qwen3:8b",
  model_id: "lpm_local",
} as const;
const GPT = {
  provider: "groq",
  model: "openai/gpt-oss-120b",
  model_id: "lpm_gpt",
} as const;

function role(overrides: Partial<MyRole> = {}): MyRole {
  return {
    effective: LOCAL,
    source: "global",
    default: LOCAL,
    default_is_latest: false,
    ...overrides,
  };
}

function settings(overrides: Partial<MySettings> = {}): MySettings {
  return {
    planning: role(),
    answer: role(),
    models: [
      {
        id: "lpm_gpt",
        provider: "groq",
        model: "openai/gpt-oss-120b",
        is_latest: true,
      },
      {
        id: "lpm_local",
        provider: "local",
        model: "qwen3:8b",
        is_latest: false,
      },
    ],
    ...overrides,
  };
}

function show(data: MySettings) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RoleSelects settings={data} />
    </QueryClientProvider>,
  );
}

function options(name: string): (string | null)[] {
  return within(screen.getByRole("combobox", { name }))
    .getAllByRole("option")
    .map((option) => option.textContent);
}

describe("RoleSelects", () => {
  afterEach(cleanup);

  it("starts with the default, then every model the user can pick", () => {
    show(settings());

    expect(screen.getByRole("combobox", { name: "Planning" })).toHaveValue("");
    expect(options("Planning")).toEqual([
      "Default: Local · qwen3:8b",
      "Groq · openai/gpt-oss-120b · Latest",
      "Local · qwen3:8b",
    ]);
    expect(screen.getAllByText(LOCAL_HINT)).toHaveLength(2);
  });

  it("names a latest default as such", () => {
    show(
      settings({
        answer: role({ effective: GPT, default: GPT, default_is_latest: true }),
      }),
    );

    expect(options("Answers")[0]).toBe(
      "Default: Groq · openai/gpt-oss-120b (latest)",
    );
    // Answers run on Groq: only planning gets the local hint.
    expect(screen.getAllByText(LOCAL_HINT)).toHaveLength(1);
  });

  it("keeps a pick that can't be used, and says what runs instead", () => {
    show(
      settings({
        answer: role({
          source: "global",
          effective: GPT,
          default: GPT,
          picked_model_id: "lpm_grok",
          fallback_reason: "no_key",
        }),
      }),
    );

    const answers = screen.getByRole("combobox", { name: "Answers" });
    expect(answers).toHaveValue("lpm_grok");
    expect(
      within(answers).getByRole("option", {
        name: "Your pick (not available)",
      }),
    ).toBeDisabled();
    expect(
      screen.getByText(
        "Your pick can't be used now: its provider has no API key. Groq · openai/gpt-oss-120b is used instead.",
      ),
    ).toBeInTheDocument();
  });

  it("explains a default that falls back to the local model", () => {
    show(
      settings({
        planning: role({
          source: "fallback",
          default: LOCAL,
          default_is_latest: true,
          fallback_reason: "no_ready_model",
        }),
      }),
    );

    expect(
      screen.getByText(
        "The default can't be used now: its provider has no ready model yet. Local · qwen3:8b is used instead.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a usable pick as chosen", () => {
    show(
      settings({
        planning: role({
          source: "user",
          effective: GPT,
          picked_model_id: "lpm_gpt",
        }),
      }),
    );

    expect(screen.getByRole("combobox", { name: "Planning" })).toHaveValue(
      "lpm_gpt",
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
