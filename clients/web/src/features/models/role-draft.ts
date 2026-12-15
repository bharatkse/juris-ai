import type {
  ModelOption,
  ProviderModels,
  ReasoningEffort,
  RoleChoice,
  RoleProvider,
  UpdateLLMRole,
} from "./api";

/** A role as the form edits it: numbers as typed, "" for "not set". */
export interface RoleDraft {
  provider: RoleProvider;
  model: string;
  reasoningEffort: ReasoningEffort | "";
  temperature: string;
  maxTokens: string;
}

export function draftFrom(role: RoleChoice): RoleDraft {
  return {
    provider: role.provider,
    model: role.model,
    reasoningEffort: role.reasoning_effort ?? "",
    temperature:
      role.temperature === null || role.temperature === undefined
        ? ""
        : String(role.temperature),
    maxTokens:
      role.max_tokens === null || role.max_tokens === undefined
        ? ""
        : String(role.max_tokens),
  };
}

export function sameDraft(a: RoleDraft, b: RoleDraft): boolean {
  return (
    a.provider === b.provider &&
    a.model === b.model &&
    a.reasoningEffort === b.reasoningEffort &&
    a.temperature.trim() === b.temperature.trim() &&
    a.maxTokens.trim() === b.maxTokens.trim()
  );
}

export function modelsOf(
  providers: readonly ProviderModels[],
  provider: RoleProvider,
): ModelOption[] {
  return providers.find((entry) => entry.provider === provider)?.models ?? [];
}

export function modelOption(
  providers: readonly ProviderModels[],
  draft: Pick<RoleDraft, "provider" | "model">,
): ModelOption | undefined {
  return modelsOf(providers, draft.provider).find(
    (model) => model.id === draft.model,
  );
}

/**
 * Another provider: its first model, and no reasoning effort unless that
 * model takes one (the server ignores it otherwise, so don't send it).
 */
export function withProvider(
  draft: RoleDraft,
  providers: readonly ProviderModels[],
  provider: RoleProvider,
): RoleDraft {
  const first = modelsOf(providers, provider)[0];
  return withModel(
    { ...draft, provider, model: first?.id ?? "" },
    providers,
    first?.id ?? "",
  );
}

export function withModel(
  draft: RoleDraft,
  providers: readonly ProviderModels[],
  model: string,
): RoleDraft {
  const next = { ...draft, model };
  const option = modelOption(providers, next);
  return option?.supports_reasoning_effort
    ? next
    : { ...next, reasoningEffort: "" };
}

export type DraftProblem = Partial<
  Record<"model" | "temperature" | "maxTokens", string>
>;

/** The request for a draft, or what's wrong with it. */
export function toRequest(
  draft: RoleDraft,
  version: number,
): { body: UpdateLLMRole } | { problems: DraftProblem } {
  const problems: DraftProblem = {};
  if (!draft.model) problems.model = "Choose a model.";
  const temperature = draft.temperature.trim();
  const maxTokens = draft.maxTokens.trim();
  const temperatureValue = temperature === "" ? null : Number(temperature);
  if (
    temperatureValue !== null &&
    !(temperatureValue >= 0 && temperatureValue <= 2)
  ) {
    problems.temperature = "Enter a number from 0 to 2, or leave it empty.";
  }
  const maxTokensValue = maxTokens === "" ? null : Number(maxTokens);
  if (
    maxTokensValue !== null &&
    !(Number.isInteger(maxTokensValue) && maxTokensValue >= 1)
  ) {
    problems.maxTokens =
      "Enter a whole number of 1 or more, or leave it empty.";
  }
  if (Object.keys(problems).length > 0) return { problems };
  return {
    body: {
      provider: draft.provider,
      model: draft.model,
      temperature: temperatureValue,
      max_tokens: maxTokensValue,
      reasoning_effort:
        draft.reasoningEffort === "" ? null : draft.reasoningEffort,
      version,
    },
  };
}
