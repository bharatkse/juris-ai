"use client";

import { useId, useState } from "react";
import { toast } from "sonner";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";

import {
  LATEST,
  type Default,
  type Defaults,
  type Provider,
  type ProviderName,
  type RoleName,
} from "../api";
import {
  errorMessage,
  FALLBACK_MESSAGE,
  modelName,
  ROLE_LABEL,
  ROLES,
} from "../labels";
import { useSetDefault } from "../queries";

type Draft = { provider: ProviderName; model: string };

function usable(provider: Provider): boolean {
  return !provider.needs_key || provider.key_status === "ready";
}

/** The models a role's default can name on a provider. */
function choices(provider: Provider, current: Draft): string[] {
  const ready = provider.models
    .filter((model) => model.status === "ready")
    .map((model) => model.model);
  if (provider.provider === "local") {
    // The configured local model is always allowed, listed or not.
    return current.provider === "local" && !ready.includes(current.model)
      ? [current.model, ...ready]
      : ready;
  }
  return [LATEST, ...ready];
}

/** A provider switch starts on "Latest (auto)", or the first local model. */
function firstChoice(provider: Provider): string {
  return choices(provider, { provider: provider.provider, model: "" })[0] ?? "";
}

function DefaultRow({
  role,
  value,
  providers,
}: {
  role: RoleName;
  value: Default;
  providers: readonly Provider[];
}) {
  const id = useId();
  const save = useSetDefault();
  const saved: Draft = { provider: value.provider, model: value.model };
  const [draft, setDraft] = useState<Draft>(saved);
  const labels = new Map(providers.map((p) => [p.provider, p.label]));
  const provider = providers.find((p) => p.provider === draft.provider);
  const models = provider ? choices(provider, draft) : [draft.model];
  const changed =
    draft.provider !== saved.provider || draft.model !== saved.model;
  const { title } = ROLE_LABEL[role];
  const reason = value.fallback_reason;
  const runs = modelName(
    labels,
    value.effective.provider,
    value.effective.model,
  );

  return (
    <div
      className="border-b border-border py-4 last:border-b-0"
      data-default-role={role}
    >
      <p className="text-body font-medium text-foreground">{title}</p>
      <div className="mt-2 flex flex-col gap-2 sm:flex-row sm:items-center">
        <Select
          aria-label={`${title} default provider`}
          className="w-full sm:w-44"
          value={draft.provider}
          disabled={value.locked || save.isPending}
          onChange={(event) => {
            const next = providers.find(
              (p) => p.provider === event.target.value,
            );
            if (next)
              setDraft({ provider: next.provider, model: firstChoice(next) });
          }}
        >
          {providers.map((p) => (
            <option
              key={p.provider}
              value={p.provider}
              disabled={!usable(p) && p.provider !== saved.provider}
            >
              {usable(p) ? p.label : `${p.label} (no key)`}
            </option>
          ))}
        </Select>
        <Select
          id={id}
          aria-label={`${title} default model`}
          className="w-full sm:w-80"
          value={draft.model}
          disabled={value.locked || save.isPending || models.length === 0}
          onChange={(event) =>
            setDraft({ ...draft, model: event.target.value })
          }
        >
          {models.length === 0 ? (
            <option value="">No ready model yet</option>
          ) : null}
          {models.map((model) => (
            <option key={model} value={model}>
              {model === LATEST ? "Latest (auto)" : model}
            </option>
          ))}
        </Select>
        <Button
          size="sm"
          disabled={!changed || !draft.model || value.locked}
          loading={save.isPending}
          onClick={() =>
            save.mutate(
              { role, ...draft },
              {
                onSuccess: () => toast.success(`${title} default saved.`),
                onError: (error) => {
                  setDraft(saved);
                  toast.error(
                    errorMessage(error, "The default could not be saved."),
                  );
                },
              },
            )
          }
        >
          Save
        </Button>
      </div>
      {value.locked ? (
        <p className="mt-2 text-caption text-muted-foreground">
          Fixed by the server.
        </p>
      ) : null}
      {reason ? (
        <Alert tone="warning" className="mt-3">
          <AlertDescription>
            {`The default can't be used now: ${FALLBACK_MESSAGE[reason]}. ${runs} is used instead.`}
          </AlertDescription>
        </Alert>
      ) : value.model === LATEST ? (
        <p className="mt-2 text-caption text-muted-foreground">
          {`Now: ${runs}`}
        </p>
      ) : null}
    </div>
  );
}

/**
 * The models every user runs with unless they pick their own: a provider
 * and a model, or "Latest (auto)" (the provider's newest ready model; not
 * for local).
 */
export function GlobalDefaults({
  defaults,
  providers,
}: {
  defaults: Defaults;
  providers: readonly Provider[];
}) {
  return (
    <>
      {ROLES.map((role) => {
        const value = defaults[role];
        return (
          <DefaultRow
            // A saved change (or someone else's) starts a fresh draft.
            key={`${role}:${value.version}:${value.provider}:${value.model}`}
            role={role}
            value={value}
            providers={providers}
          />
        );
      })}
    </>
  );
}
