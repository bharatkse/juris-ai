// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/features/models/api";
import type { Default, Defaults, Provider } from "@/features/models/api";
import { GlobalDefaults } from "@/features/models/components/global-defaults";

const HINT = "Can be slow without a GPU.";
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
    hint: HINT,
    supports_latest: false,
    key_entry: true,
    ready_count: 0,
    unavailable: [],
    models: [],
    ...overrides,
  };
}

const PROVIDERS: Provider[] = [
  provider({
    models: [
      {
        id: "lpm_l1",
        model: "qwen3:8b",
        label: "qwen3:8b",
        roles: ["routing", "query"],
        status: "ready",
        is_latest: false,
      },
      {
        id: "lpm_l2",
        model: "qwen3:4b",
        label: "qwen3:4b",
        roles: ["routing", "query"],
        status: "ready",
        is_latest: false,
      },
    ],
  }),
  provider({
    provider: "groq",
    label: "Groq",
    needs_key: true,
    hint: null,
    supports_latest: true,
    key_status: "ready",
    models: [
      {
        id: "lpm_g0",
        model: "openai/gpt-oss-20b",
        label: "openai/gpt-oss-20b",
        roles: ["routing", "query"],
        status: "ready",
        is_latest: false,
        provider_created_at: "2025-01-01T00:00:00Z",
      },
      {
        id: "lpm_g1",
        model: "openai/gpt-oss-120b",
        label: "openai/gpt-oss-120b",
        roles: ["routing", "query"],
        status: "ready",
        is_latest: true,
        provider_created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: "lpm_g2",
        model: "groq/unchecked",
        label: "groq/unchecked",
        roles: ["routing", "query"],
        status: "needs_check",
        is_latest: false,
      },
    ],
  }),
  provider({
    provider: "xai",
    label: "Grok (xAI)",
    needs_key: true,
    hint: null,
    supports_latest: true,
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

const providerSelect = (title: string) =>
  screen.getByRole("combobox", { name: `${title}: provider` });
const modelSelect = (title: string) =>
  screen.getByRole("combobox", { name: `${title}: model` });

function optionTexts(select: HTMLElement): (string | null)[] {
  return within(select)
    .getAllByRole("option")
    .map((option) => option.textContent);
}

describe("GlobalDefaults", () => {
  beforeEach(() => {
    vi.spyOn(api, "setDefault").mockResolvedValue({
      routing: value(),
      query: value(),
    });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("offers local's ready models, with no latest and no Default, and a provider without a key disabled", () => {
    show({ routing: value(), query: value() });

    expect(optionTexts(providerSelect("Planning model"))).toEqual([
      "Local",
      "Groq",
      "Grok (xAI) (no key)",
    ]);
    expect(optionTexts(modelSelect("Planning model"))).toEqual([
      "qwen3:8b",
      "qwen3:4b",
    ]);
    expect(
      within(providerSelect("Planning model")).getByRole("option", {
        name: "Grok (xAI) (no key)",
      }),
    ).toBeDisabled();
  });

  it("a provider change resets the model select: Latest (auto), then ready models newest first", async () => {
    show({ routing: value(), query: value() });

    fireEvent.change(providerSelect("Answer model"), {
      target: { value: "groq" },
    });
    expect(modelSelect("Answer model")).toHaveValue("");
    expect(optionTexts(modelSelect("Answer model"))).toEqual([
      "Choose a model",
      "Latest (auto)",
      "openai/gpt-oss-120b · Latest",
      "openai/gpt-oss-20b",
    ]);
    expect(api.setDefault).not.toHaveBeenCalled();

    fireEvent.change(modelSelect("Answer model"), {
      target: { value: "latest" },
    });
    await waitFor(() =>
      expect(api.setDefault).toHaveBeenCalledWith("query", {
        provider: "groq",
        model: "latest",
      }),
    );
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

    expect(screen.getByText("Now: openai/gpt-oss-120b")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Using Local · qwen3:8b: the default can't be used (its provider has no API key).",
      ),
    ).toBeInTheDocument();
  });

  it("a locked default can't be changed", () => {
    show({ routing: value({ locked: true }), query: value() });

    expect(providerSelect("Planning model")).toBeDisabled();
    expect(modelSelect("Planning model")).toBeDisabled();
    expect(screen.getByText("Fixed by the server.")).toBeInTheDocument();
  });
});
