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
const SONNET = {
  provider: "anthropic",
  model: "claude-sonnet-5-6",
  model_id: "lpm_sonnet",
} as const;
const LOCAL_HINT = "Can be slow without a GPU.";

const CLAUDE_MODELS = [
  {
    id: "lpm_sonnet",
    model: "claude-sonnet-5-6",
    label: "claude-sonnet-5-6",
    supports_structured_output: true,
    is_latest: false,
    selectable: true,
    context_window: 1_000_000,
    input_price_per_mtok: 2,
    output_price_per_mtok: 10,
    reasoning_efforts: ["low", "medium", "high", "xhigh", "max"],
    default_reasoning_effort: "low",
  },
  {
    id: "lpm_opus",
    model: "claude-opus-5-6",
    label: "claude-opus-5-6",
    supports_structured_output: true,
    is_latest: false,
    selectable: false,
    context_window: 1_000_000,
    input_price_per_mtok: 4,
    output_price_per_mtok: 20,
    reasoning_efforts: ["low", "medium", "high", "xhigh", "max"],
    default_reasoning_effort: "low",
  },
] as const;

function withClaude(overrides: Partial<MySettings> = {}): MySettings {
  const base = settings();
  return {
    ...base,
    providers: [
      ...base.providers,
      {
        provider: "anthropic",
        label: "Anthropic",
        usable: true,
        key_entry: false,
        supports_latest: true,
      },
    ],
    models_by_provider: {
      ...base.models_by_provider,
      anthropic: CLAUDE_MODELS.map((m) => ({
        ...m,
        roles: ["routing", "query"],
        reasoning_efforts: [...m.reasoning_efforts],
      })),
    },
    ...overrides,
  };
}

const effortSelect = (title: string) =>
  screen.queryByRole("combobox", { name: `${title}: reasoning effort` });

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
      {
        provider: "local",
        label: "Local",
        usable: true,
        key_entry: true,
        supports_latest: false,
        hint: LOCAL_HINT,
      },
      {
        provider: "groq",
        label: "Groq",
        usable: true,
        key_entry: true,
        supports_latest: true,
      },
      {
        provider: "xai",
        label: "Grok (xAI)",
        usable: false,
        key_entry: true,
        supports_latest: true,
      },
    ],
    models_by_provider: {
      local: [
        {
          id: "lpm_local",
          model: "qwen3:8b",
          label: "qwen3:8b",
          roles: ["routing", "query"],
          supports_structured_output: true,
          is_latest: false,
          selectable: true,
          reasoning_efforts: [],
        },
      ],
      groq: [
        {
          id: "lpm_gpt",
          model: "openai/gpt-oss-120b",
          label: "openai/gpt-oss-120b",
          roles: ["routing", "query"],
          supports_structured_output: true,
          is_latest: true,
          selectable: true,
          reasoning_efforts: [],
        },
        {
          id: "lpm_gpt20",
          model: "openai/gpt-oss-20b",
          label: "openai/gpt-oss-20b",
          roles: ["routing", "query"],
          supports_structured_output: true,
          is_latest: false,
          selectable: true,
          reasoning_efforts: [],
        },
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
      expect(api.setRole).toHaveBeenCalledWith("query", "lpm_gpt20", null),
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
      expect(api.setRole).toHaveBeenCalledWith("routing", null, null),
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

describe("RoleSelects with Anthropic", () => {
  beforeEach(() => {
    vi.spyOn(api, "setRole").mockResolvedValue(settings());
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("lists Claude models with context and price; a gated one is disabled", () => {
    show(withClaude());
    fireEvent.change(providerSelect("Answer model"), {
      target: { value: "anthropic" },
    });

    const model = modelSelect("Answer model")!;
    expect(texts(model)).toEqual([
      "Choose a model",
      "claude-sonnet-5-6 · 1M context · $2 / $10 per 1M tokens",
      "claude-opus-5-6 · 1M context · $4 / $20 per 1M tokens (not enabled)",
    ]);
    expect(
      within(model).getByRole("option", { name: /claude-opus-5-6/ }),
    ).toBeDisabled();
    // No effort select until a model is saved.
    expect(effortSelect("Answer model")).not.toBeInTheDocument();
  });

  it("says the server has no key for an env-only provider", () => {
    show(
      withClaude({
        providers: [
          {
            provider: "local",
            label: "Local",
            usable: true,
            key_entry: true,
            supports_latest: false,
            hint: LOCAL_HINT,
          },
          {
            provider: "anthropic",
            label: "Anthropic",
            usable: false,
            unavailable_reason: "no_key",
            key_entry: false,
            supports_latest: true,
          },
        ],
      }),
    );

    const option = within(providerSelect("Answer model")).getByRole("option", {
      name: "Anthropic (API key not configured)",
    });
    expect(option).toBeDisabled();
  });

  it("offers the picked model's efforts, Auto (low) first, and saves one", async () => {
    show(
      withClaude({
        answer: role({ source: "user", effective: SONNET, picked: SONNET }),
      }),
    );

    const effort = effortSelect("Answer model")!;
    expect(effort).toHaveValue("");
    expect(texts(effort)).toEqual([
      "Auto (low)",
      "Low",
      "Medium",
      "High",
      "Extra high",
      "Max",
    ]);
    fireEvent.change(effort, { target: { value: "high" } });
    await waitFor(() =>
      expect(api.setRole).toHaveBeenCalledWith("query", "lpm_sonnet", "high"),
    );
  });

  it("shows a saved effort, and Auto puts it back to null", async () => {
    show(
      withClaude({
        answer: role({
          source: "user",
          effective: { ...SONNET, reasoning_effort: "medium" },
          picked: { ...SONNET, reasoning_effort: "medium" },
        }),
      }),
    );

    expect(effortSelect("Answer model")).toHaveValue("medium");
    fireEvent.change(effortSelect("Answer model")!, { target: { value: "" } });
    await waitFor(() =>
      expect(api.setRole).toHaveBeenCalledWith("query", "lpm_sonnet", null),
    );
  });

  it("has no effort select for a model that takes none", () => {
    show(
      settings({
        answer: role({ source: "user", effective: GPT, picked: GPT }),
      }),
    );

    expect(effortSelect("Answer model")).not.toBeInTheDocument();
  });
});

describe("RoleSelects with a provider this app has never heard of", () => {
  afterEach(cleanup);

  it("takes its name, models, roles and hint from the server", () => {
    const base = settings();
    show({
      ...base,
      providers: [
        ...base.providers,
        {
          provider: "acme",
          label: "Acme AI",
          usable: true,
          key_entry: true,
          hint: "Hosted in Pune.",
          supports_latest: true,
        },
      ],
      models_by_provider: {
        ...base.models_by_provider,
        acme: [
          {
            id: "lpm_acme",
            model: "acme/large-1",
            label: "Acme Large",
            roles: ["query"],
            supports_structured_output: true,
            is_latest: true,
            selectable: true,
            reasoning_efforts: ["low"],
          },
        ],
      },
      answer: role({
        default: { provider: "acme", model: "acme/large-1" },
      }),
    });

    expect(screen.getByText("Default: Acme AI · Acme Large")).toBeVisible();
    for (const title of ["Planning model", "Answer model"])
      fireEvent.change(providerSelect(title), { target: { value: "acme" } });
    expect(screen.getAllByText("Hosted in Pune.")).toHaveLength(2);
    expect(texts(modelSelect("Answer model")!)).toEqual([
      "Choose a model",
      "Acme Large · Latest",
    ]);
    // Not offered for a role it doesn't serve.
    expect(texts(modelSelect("Planning model")!)).toEqual([
      "No ready model yet",
    ]);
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
