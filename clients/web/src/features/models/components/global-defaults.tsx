"use client";

import { useState } from "react";
import { toast } from "sonner";

import { useUnsavedChange } from "@/features/settings/unsaved-changes";

import {
  LATEST,
  type Default,
  type Defaults,
  type Provider,
  type RoleName,
} from "../api";
import {
  errorMessage,
  FALLBACK_MESSAGE,
  modelName,
  newestFirst,
  ROLE_LABEL,
  ROLES,
} from "../labels";
import { useSetDefault } from "../queries";
import { RoleRow, type Option } from "./role-row";

/** The model select's value while no model is chosen yet. */
const NONE = "";

function usable(provider: Provider): boolean {
  return !provider.needs_key || provider.key_status === "ready";
}

/**
 * The models a role's default can name on a provider: "Latest (auto)"
 * first (when the provider supports it), then its ready models, newest first.
 */
function choices(provider: Provider, role: RoleName): Option[] {
  const ready = provider.models
    .filter((model) => model.status === "ready" && model.roles.includes(role))
    .sort(newestFirst)
    .map((model) => ({
      value: model.model,
      label: model.is_latest ? `${model.label} · Latest` : model.label,
    }));
  return provider.supports_latest
    ? [{ value: LATEST, label: "Latest (auto)" }, ...ready]
    : ready;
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
  const save = useSetDefault();
  // A provider chosen but no model yet: nothing is saved until a model is.
  const [provider, setProvider] = useState<string>(value.provider);
  useUnsavedChange(provider !== value.provider);
  const { title } = ROLE_LABEL[role];
  const reason = value.fallback_reason;
  const modelsOf = (name: string) =>
    providers.find((p) => p.provider === name)?.models;
  const runs = modelName(
    providers,
    modelsOf(value.effective.provider),
    value.effective,
  );

  const target = providers.find((p) => p.provider === provider);
  const models = target ? choices(target, role) : [];
  const model = provider === value.provider ? value.model : NONE;
  if (model !== NONE && !models.some((option) => option.value === model))
    // A saved model can be in use without being listed (the server's
    // configured local model); one that can't be used says so.
    models.unshift({
      value: model,
      label: reason ? `${model} (unavailable)` : model,
      disabled: Boolean(reason),
    });
  if (model === NONE)
    models.unshift({
      value: NONE,
      label: models.length ? "Choose a model" : "No ready model yet",
      disabled: true,
    });

  return (
    <RoleRow
      title={title}
      testId={`default-${role}`}
      provider={provider}
      providers={providers.map((p) => ({
        value: p.provider,
        label: usable(p) ? p.label : `${p.label} (no key)`,
        disabled: !usable(p) && p.provider !== value.provider,
      }))}
      model={model}
      models={models}
      disabled={value.locked || save.isPending}
      onProvider={setProvider}
      onModel={(next) => {
        if (
          !target ||
          next === NONE ||
          (provider === value.provider && next === value.model)
        )
          return;
        save.mutate(
          { role, provider: target.provider, model: next },
          {
            onSuccess: () => toast.success(`${title} default saved.`),
            onError: (error) => {
              setProvider(value.provider);
              toast.error(
                errorMessage(error, "The default could not be saved."),
              );
            },
          },
        );
      }}
    >
      {value.locked ? <p>Fixed by the server.</p> : null}
      {reason ? (
        <p className="text-foreground">
          {`Using ${runs}: the default can't be used (${FALLBACK_MESSAGE[reason]}).`}
        </p>
      ) : value.model === LATEST && provider === value.provider ? (
        <p>{`Now: ${value.effective.model}`}</p>
      ) : null}
      {target?.hint ? <p>{target.hint}</p> : null}
    </RoleRow>
  );
}

/**
 * The models every user runs with unless they pick their own: a provider
 * and a model, or "Latest (auto)" (the provider's newest ready model, where
 * it supports that). A model change saves at once.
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
            // A saved change (or someone else's) starts the row afresh.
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
