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
import type { MyRole, MySettings } from "@/features/models/api";
import {
  DefaultsOnly,
  RoleSelects,
} from "@/features/models/components/role-selects";
import { LOCAL_HINT } from "@/features/models/labels";
import { ApiError } from "@/lib/api/errors";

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
const GROK_OLD = {
  provider: "xai",
  model: "grok-4.20-0309-non-reasoning",
  model_id: "lpm_grok_old",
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
    overrides_enabled: true,
    planning: role(),
    answer: role(),
    providers: [
      { provider: "local", label: "Local", usable: true },
      { provider: "groq", label: "Groq", usable: true },
      { provider: "xai", label: "Grok (xAI)", usable: false },
    ],
    models_by_provider: {
      local: [{ id: "lpm_local", model: "qwen3:8b", is_latest: false }],
      groq: [
        { id: "lpm_gpt", model: "openai/gpt-oss-120b", is_latest: true },
        { id: "lpm_gpt20", model: "openai/gpt-oss-20b", is_latest: false },
      ],
      xai: [],
    },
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

const providerSelect = (title: string) =>
  screen.getByRole("combobox", { name: `${title}: provider` });
const modelSelect = (title: string) =>
  screen.queryByRole("combobox", { name: `${title}: model` });

function texts(select: HTMLElement): (string | null)[] {
  return within(select)
    .getAllByRole("option")
    .map((option) => option.textContent);
}

describe("RoleSelects", () => {
  beforeEach(() => {
    vi.spyOn(api, "setRole").mockResolvedValue(settings());
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("starts on Default, with no model select, and says what the default is", () => {
    show(settings());

    expect(providerSelect("Planning model")).toHaveValue("default");
    expect(modelSelect("Planning model")).not.toBeInTheDocument();
    expect(screen.getAllByText("Default: Local · qwen3:8b")).toHaveLength(2);
    expect(screen.getAllByText(LOCAL_HINT)).toHaveLength(2);
  });

  it("disables a provider without a key", () => {
    show(settings());

    expect(texts(providerSelect("Answer model"))).toEqual([
      "Default",
      "Local",
      "Groq",
      "Grok (xAI) (no key)",
    ]);
    expect(
      within(providerSelect("Answer model")).getByRole("option", {
        name: "Grok (xAI) (no key)",
      }),
    ).toBeDisabled();
  });

  it("a provider change resets the model select to that provider's models; a model saves", async () => {
    show(
      settings({
        answer: role({ source: "user", effective: GPT, picked: GPT }),
      }),
    );
    expect(modelSelect("Answer model")).toHaveValue("lpm_gpt");

    fireEvent.change(providerSelect("Answer model"), {
      target: { value: "local" },
    });
    expect(modelSelect("Answer model")).toHaveValue("");
    expect(texts(modelSelect("Answer model")!)).toEqual([
      "Choose a model",
      "qwen3:8b",
    ]);
    expect(api.setRole).not.toHaveBeenCalled();

    fireEvent.change(providerSelect("Answer model"), {
      target: { value: "groq" },
    });
    expect(texts(modelSelect("Answer model")!)).toEqual([
      "openai/gpt-oss-120b · Latest",
      "openai/gpt-oss-20b",
    ]);
    fireEvent.change(modelSelect("Answer model")!, {
      target: { value: "lpm_gpt20" },
    });
    await waitFor(() =>
      expect(api.setRole).toHaveBeenCalledWith("query", "lpm_gpt20"),
    );
  });

  it("Default hides the model select and puts the role back on the default", async () => {
    show(
      settings({
        planning: role({ source: "user", effective: GPT, picked: GPT }),
      }),
    );

    fireEvent.change(providerSelect("Planning model"), {
      target: { value: "default" },
    });
    expect(modelSelect("Planning model")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(api.setRole).toHaveBeenCalledWith("routing", null),
    );
  });

  it("a failed save goes back to what was saved", async () => {
    vi.mocked(api.setRole).mockRejectedValue(
      new ApiError({ code: "X", message: "x", httpStatus: 500 }),
    );
    show(
      settings({
        planning: role({ source: "user", effective: GPT, picked: GPT }),
      }),
    );

    fireEvent.change(providerSelect("Planning model"), {
      target: { value: "default" },
    });
    await waitFor(() =>
      expect(providerSelect("Planning model")).toHaveValue("groq"),
    );
    expect(modelSelect("Planning model")).toHaveValue("lpm_gpt");
  });

  it("shows a pick that can't be used as unavailable, and what runs instead", () => {
    show(
      settings({
        answer: role({
          effective: LOCAL,
          picked: GROK_OLD,
          fallback_reason: "no_key",
        }),
      }),
    );

    expect(providerSelect("Answer model")).toHaveValue("xai");
    const model = modelSelect("Answer model")!;
    expect(model).toHaveValue("lpm_grok_old");
    expect(
      within(model).getByRole("option", {
        name: "grok-4.20-0309-non-reasoning (unavailable)",
      }),
    ).toBeDisabled();
    expect(
      screen.getByText(
        "Using Local · qwen3:8b: your pick can't be used (its provider has no API key).",
      ),
    ).toBeInTheDocument();
  });

  it("explains a default that falls back to the local model", () => {
    show(
      settings({
        planning: role({
          source: "fallback",
          default: GPT,
          default_is_latest: true,
          fallback_reason: "no_ready_model",
        }),
      }),
    );

    expect(
      screen.getByText("Default: Groq · openai/gpt-oss-120b (latest)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Using Local · qwen3:8b: the default can't be used (its provider has no ready model yet).",
      ),
    ).toBeInTheDocument();
  });
});

describe("DefaultsOnly", () => {
  afterEach(cleanup);

  it("names what everyone runs with", () => {
    render(
      <DefaultsOnly
        settings={settings({
          overrides_enabled: false,
          answer: role({ default: GPT, default_is_latest: true }),
        })}
      />,
    );

    expect(
      screen.getByText("Your administrator chooses the models."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Groq · openai/gpt-oss-120b (latest)"),
    ).toBeInTheDocument();
  });
});
