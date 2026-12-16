// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Default, Defaults, Provider } from "@/features/models/api";
import { GlobalDefaults } from "@/features/models/components/global-defaults";

const LOCAL_EFFECTIVE = { provider: "local", model: "qwen3:8b" } as const;

function value(overrides: Partial<Default> = {}): Default {
  return {
    provider: "local",
    model: "qwen3:8b",
    source: "default",
    locked: false,
    version: 0,
    effective: LOCAL_EFFECTIVE,
    ...overrides,
  };
}

function provider(overrides: Partial<Provider>): Provider {
  return {
    provider: "local",
    label: "Local",
    needs_key: false,
    models_url: "https://example.com",
    from_env: false,
    models: [],
    ...overrides,
  };
}

const PROVIDERS: Provider[] = [
  provider({
    models: [
      { id: "lpm_l1", model: "qwen3:8b", status: "ready", is_latest: false },
      { id: "lpm_l2", model: "qwen3:4b", status: "ready", is_latest: false },
    ],
  }),
  provider({
    provider: "groq",
    label: "Groq",
    needs_key: true,
    key_status: "ready",
    models: [
      {
        id: "lpm_g1",
        model: "openai/gpt-oss-120b",
        status: "ready",
        is_latest: true,
      },
      {
        id: "lpm_g2",
        model: "groq/unchecked",
        status: "needs_check",
        is_latest: false,
      },
    ],
  }),
  provider({
    provider: "xai",
    label: "Grok (xAI)",
    needs_key: true,
    key_status: "none",
  }),
];

function show(defaults: Defaults) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <GlobalDefaults defaults={defaults} providers={PROVIDERS} />
    </QueryClientProvider>,
  );
}

function optionTexts(name: string): (string | null)[] {
  return within(screen.getByRole("combobox", { name }))
    .getAllByRole("option")
    .map((option) => option.textContent);
}

describe("GlobalDefaults", () => {
  afterEach(cleanup);

  it("offers local's ready models, with no latest, and a provider without a key disabled", () => {
    show({ routing: value(), query: value() });

    expect(optionTexts("Planning default model")).toEqual([
      "qwen3:8b",
      "qwen3:4b",
    ]);
    const xai = within(
      screen.getByRole("combobox", { name: "Planning default provider" }),
    ).getByRole("option", { name: "Grok (xAI) (no key)" });
    expect(xai).toBeDisabled();
  });

  it("switching to a hosted provider starts on Latest (auto), ready models only", () => {
    show({ routing: value(), query: value() });

    fireEvent.change(
      screen.getByRole("combobox", { name: "Answers default provider" }),
      {
        target: { value: "groq" },
      },
    );
    const model = screen.getByRole("combobox", {
      name: "Answers default model",
    });
    expect(model).toHaveValue("latest");
    expect(optionTexts("Answers default model")).toEqual([
      "Latest (auto)",
      "openai/gpt-oss-120b",
    ]);
    const answers = screen.getByText("Answers").closest("[data-default-role]")!;
    expect(
      within(answers as HTMLElement).getByRole("button", { name: "Save" }),
    ).toBeEnabled();
  });

  it("says what latest runs now, and why a default falls back", () => {
    show({
      routing: value({
        provider: "groq",
        model: "latest",
        effective: { provider: "groq", model: "openai/gpt-oss-120b" },
      }),
      query: value({
        provider: "groq",
        model: "latest",
        fallback_reason: "no_key",
      }),
    });

    expect(
      screen.getByText("Now: Groq · openai/gpt-oss-120b"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "The default can't be used now: its provider has no API key. Local · qwen3:8b is used instead.",
      ),
    ).toBeInTheDocument();
  });

  it("a locked default can't be changed", () => {
    show({ routing: value({ locked: true }), query: value() });

    expect(
      screen.getByRole("combobox", { name: "Planning default provider" }),
    ).toBeDisabled();
    expect(screen.getByText("Fixed by the server.")).toBeInTheDocument();
  });
});
