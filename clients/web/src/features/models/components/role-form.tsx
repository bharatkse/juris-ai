"use client";

import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";

import type {
  ProviderModels,
  ReasoningEffort,
  RoleChoice,
  RoleProvider,
  UpdateLLMRole,
} from "../api";
import { EFFORT_LABEL, PROVIDER_LABEL, REASONING_EFFORTS } from "../labels";
import {
  draftFrom,
  modelOption,
  modelsOf,
  sameDraft,
  toRequest,
  withModel,
  withProvider,
  type DraftProblem,
  type RoleDraft,
} from "../role-draft";

export function roleKey(role: RoleChoice, version: number): string {
  return JSON.stringify([role, version]);
}

/**
 * Provider, model, reasoning effort and (under "More options") temperature
 * and output cap for one LLM role. The lists are what the server says the
 * role may use: models with structured output, and for a user only those an
 * admin allows. A provider with no key available is listed but can't be
 * chosen.
 *
 * Give it a `key` from `roleKey()`: a saved change (or someone else's)
 * remounts it with the new value.
 */
export function RoleForm({
  label,
  initial,
  version,
  providers,
  disabled = false,
  saving = false,
  submitLabel = "Save",
  onSubmit,
  onCancel,
}: {
  /** Names the controls for screen readers, e.g. "Planning". */
  label: string;
  initial: RoleChoice;
  version: number;
  providers: readonly ProviderModels[];
  disabled?: boolean;
  saving?: boolean;
  submitLabel?: string;
  onSubmit: (body: UpdateLLMRole) => void;
  onCancel?: () => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState<RoleDraft>(() => draftFrom(initial));
  const [problems, setProblems] = useState<DraftProblem>({});
  const start = draftFrom(initial);

  const models = modelsOf(providers, draft.provider);
  const current = modelOption(providers, draft);
  const providerListed = providers.some(
    (entry) => entry.provider === draft.provider,
  );
  const unchanged = sameDraft(draft, start) && onCancel === undefined;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const result = toRequest(draft, version);
    if ("problems" in result) {
      setProblems(result.problems);
      return;
    }
    setProblems({});
    onSubmit(result.body);
  }

  return (
    <form
      className="space-y-3 py-4"
      onSubmit={submit}
      aria-label={`${label} settings`}
    >
      <fieldset
        disabled={disabled || saving}
        className="grid min-w-0 gap-3 sm:grid-cols-2"
      >
        <label
          className="flex min-w-0 flex-col gap-1 text-caption text-muted-foreground"
          htmlFor={`${id}-provider`}
        >
          Provider
          <Select
            className="w-full min-w-0"
            id={`${id}-provider`}
            aria-label={`${label} provider`}
            value={draft.provider}
            onChange={(event) =>
              setDraft(
                withProvider(
                  draft,
                  providers,
                  event.target.value as RoleProvider,
                ),
              )
            }
          >
            {providerListed ? null : (
              <option value={draft.provider} disabled>
                {PROVIDER_LABEL[draft.provider]} (not available)
              </option>
            )}
            {providers.map((entry) => (
              <option
                key={entry.provider}
                value={entry.provider}
                disabled={!entry.configured || entry.models.length === 0}
              >
                {PROVIDER_LABEL[entry.provider]}
                {!entry.configured
                  ? " (no API key)"
                  : entry.models.length === 0
                    ? " (no models)"
                    : ""}
              </option>
            ))}
          </Select>
        </label>
        <label
          className="flex min-w-0 flex-col gap-1 text-caption text-muted-foreground"
          htmlFor={`${id}-model`}
        >
          Model
          <Select
            className="w-full min-w-0"
            id={`${id}-model`}
            aria-label={`${label} model`}
            aria-invalid={problems.model ? true : undefined}
            value={draft.model}
            onChange={(event) =>
              setDraft(withModel(draft, providers, event.target.value))
            }
          >
            {current || !draft.model ? null : (
              <option value={draft.model} disabled>
                {draft.model} (not available)
              </option>
            )}
            {models.map((model) => (
              <option key={model.id} value={model.id}>
                {model.id}
                {model.reasoning ? " (reasoning)" : ""}
              </option>
            ))}
          </Select>
          {problems.model ? (
            <span className="text-danger">{problems.model}</span>
          ) : null}
        </label>
        {current?.supports_reasoning_effort ? (
          <label
            className="flex min-w-0 flex-col gap-1 text-caption text-muted-foreground"
            htmlFor={`${id}-effort`}
          >
            Reasoning effort
            <Select
              className="w-full min-w-0"
              id={`${id}-effort`}
              aria-label={`${label} reasoning effort`}
              value={draft.reasoningEffort}
              onChange={(event) =>
                setDraft({
                  ...draft,
                  reasoningEffort: event.target.value as ReasoningEffort | "",
                })
              }
            >
              <option value="">Provider default</option>
              {REASONING_EFFORTS.map((effort) => (
                <option key={effort} value={effort}>
                  {EFFORT_LABEL[effort]}
                </option>
              ))}
            </Select>
          </label>
        ) : null}
      </fieldset>
      <details className="text-body">
        <summary className="cursor-pointer text-caption text-muted-foreground">
          More options
        </summary>
        <fieldset
          disabled={disabled || saving}
          className="mt-3 grid min-w-0 gap-3 sm:grid-cols-2"
        >
          <label
            className="flex min-w-0 flex-col gap-1 text-caption text-muted-foreground"
            htmlFor={`${id}-temperature`}
          >
            Temperature (0–2; empty: the default)
            <Input
              id={`${id}-temperature`}
              type="number"
              step="any"
              min={0}
              max={2}
              aria-invalid={problems.temperature ? true : undefined}
              value={draft.temperature}
              onChange={(event) =>
                setDraft({ ...draft, temperature: event.target.value })
              }
            />
            {problems.temperature ? (
              <span className="text-danger">{problems.temperature}</span>
            ) : null}
          </label>
          <label
            className="flex min-w-0 flex-col gap-1 text-caption text-muted-foreground"
            htmlFor={`${id}-max-tokens`}
          >
            Longest reply in tokens (empty: no cap)
            <Input
              id={`${id}-max-tokens`}
              type="number"
              min={1}
              step={1}
              aria-invalid={problems.maxTokens ? true : undefined}
              value={draft.maxTokens}
              onChange={(event) =>
                setDraft({ ...draft, maxTokens: event.target.value })
              }
            />
            {problems.maxTokens ? (
              <span className="text-danger">{problems.maxTokens}</span>
            ) : null}
          </label>
        </fieldset>
      </details>
      <div className="flex justify-end gap-2">
        {onCancel ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={saving}
            onClick={onCancel}
          >
            Cancel
          </Button>
        ) : null}
        <Button
          type="submit"
          size="sm"
          variant="outline"
          disabled={disabled || unchanged}
          loading={saving}
        >
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
