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
  LOCAL_HINT,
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
 * first (hosted only), then its ready models, newest first.
 */
function choices(provider: Provider): Option[] {
  const ready = provider.models
    .filter((model) => model.status === "ready")
    .sort(newestFirst)
    .map((model) => ({
      value: model.model,
      label: model.is_latest ? `${model.model} · Latest` : model.model,
    }));
  return provider.provider === "local"
    ? ready
    : [{ value: LATEST, label: "Latest (auto)" }, ...ready];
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
  const labels = new Map(providers.map((p) => [p.provider, p.label]));
  const { title } = ROLE_LABEL[role];
  const reason = value.fallback_reason;
  const runs = modelName(
    labels,
    value.effective.provider,
    value.effective.model,
  );

  const target = providers.find((p) => p.provider === provider);
  const models = target ? choices(target) : [];
  const model = provider === value.provider ? value.model : NONE;
  if (model !== NONE && !models.some((option) => option.value === model))
    // The configured local model is allowed listed or not; anything else
    // saved but no longer ready is shown as it is.
    models.unshift({
      value: model,
      label: provider === "local" ? model : `${model} (unavailable)`,
      disabled: provider !== "local",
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
      {provider === "local" ? <p>{LOCAL_HINT}</p> : null}
    </RoleRow>
  );
}

/**
 * The models every user runs with unless they pick their own: a provider
 * and a model, or "Latest (auto)" (the provider's newest ready model; not
 * for local). A model change saves at once.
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
