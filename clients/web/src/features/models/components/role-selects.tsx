"use client";

import { useState } from "react";
import { toast } from "sonner";

import { useUnsavedChange } from "@/features/settings/unsaved-changes";

import type { MyRole, MySettings, ReasoningEffort, RoleName } from "../api";
import {
  autoEffortLabel,
  EFFORT_LABEL,
  errorMessage,
  FALLBACK_MESSAGE,
  modelOptionLabel,
  myModelName,
  ROLE_FIELD,
  ROLE_LABEL,
  ROLES,
} from "../labels";
import { useSetRole } from "../queries";
import { RoleRow, type Option } from "./role-row";

/** The provider select's value for "follow the global default" (null). */
export const DEFAULT = "default";
/** The model select's value while no model is chosen yet. */
const NONE = "";
/** The effort select's value for Auto (no effort of the user's: null). */
const AUTO = "";

export function defaultLabel(settings: MySettings, role: MyRole): string {
  const name = myModelName(settings, role.default);
  return `${name}${role.default_is_latest ? " (latest)" : ""}`;
}

/** What runs, when the first choice can't be used: one line, what and why. */
function fallbackLine(settings: MySettings, role: MyRole): string | null {
  const reason = role.fallback_reason;
  if (!reason) return null;
  const runs = myModelName(settings, role.effective);
  const what = role.picked ? "your pick" : "the default";
  return `Using ${runs}: ${what} can't be used (${FALLBACK_MESSAGE[reason]}).`;
}

type Provider = MySettings["providers"][number];

/** "Name (API key not configured)" for a server-side key that's
 * missing; "(no key)" for one the admin can enter here. */
export function providerLabel(p: Provider): string {
  if (p.usable) return p.label;
  if (p.unavailable_reason === "no_key" && p.key_entry === false)
    return `${p.label} (API key not configured)`;
  return `${p.label} (no key)`;
}

function MyRoleRow({
  role,
  settings,
}: {
  role: RoleName;
  settings: MySettings;
}) {
  const save = useSetRole();
  const current = settings[ROLE_FIELD[role]];
  const picked = current.picked ?? null;
  const saved = picked ? picked.provider : DEFAULT;
  // A provider chosen but no model yet: nothing is saved until a model is.
  const [provider, setProvider] = useState<string>(saved);
  useUnsavedChange(provider !== saved);
  const { title } = ROLE_LABEL[role];

  const providers: Option[] = [
    { value: DEFAULT, label: "Default" },
    ...settings.providers.map((p) => ({
      value: p.provider,
      label: providerLabel(p),
      // The saved pick's provider stays selectable, so the select can show it.
      disabled: !p.usable && p.provider !== saved,
    })),
  ];

  let models: Option[] | null = null;
  let model = NONE;
  if (provider !== DEFAULT) {
    const ready = (settings.models_by_provider[provider] ?? []).filter((m) =>
      m.roles.includes(role),
    );
    models = ready.map((m) => ({
      value: m.id,
      label: modelOptionLabel(m),
      // A model behind a flag stays visible, so its price can be seen.
      disabled: m.selectable === false && m.id !== picked?.model_id,
    }));
    const pickId = picked?.model_id ?? null;
    if (picked && picked.provider === provider && pickId) {
      model = pickId;
      if (!ready.some((m) => m.id === pickId))
        models.unshift({
          value: pickId,
          label: `${picked.model} (unavailable)`,
          disabled: true,
        });
    }
    if (model === NONE)
      models.unshift({
        value: NONE,
        label: ready.length ? "Choose a model" : "No ready model yet",
        disabled: true,
      });
  }

  // The effort select: only for the saved pick's model, and only when it
  // takes an effort; it offers only that model's values, Auto first.
  let efforts: Option[] | null = null;
  const pickedModel =
    picked && picked.provider === provider
      ? (settings.models_by_provider[provider] ?? []).find(
          (m) => m.id === picked.model_id,
        )
      : undefined;
  if (pickedModel?.reasoning_efforts?.length) {
    efforts = [
      { value: AUTO, label: autoEffortLabel(pickedModel) },
      ...pickedModel.reasoning_efforts.map((value) => ({
        value,
        label: EFFORT_LABEL[value],
      })),
    ];
  }
  const effort = picked?.reasoning_effort ?? AUTO;

  function pick(
    modelId: string | null,
    reasoningEffort: ReasoningEffort | null = null,
  ) {
    save.mutate(
      { role, modelId, reasoningEffort },
      {
        onSuccess: () =>
          toast.success(`${title} saved. It applies from your next question.`),
        onError: (error) => {
          setProvider(saved);
          toast.error(errorMessage(error, "Your choice could not be saved."));
        },
      },
    );
  }

  const fallback = fallbackLine(settings, current);
  const shown = provider === DEFAULT ? current.effective.provider : provider;
  const hint = settings.providers.find((p) => p.provider === shown)?.hint;

  return (
    <RoleRow
      title={title}
      testId={role}
      provider={provider}
      providers={providers}
      model={model}
      models={models}
      effort={effort}
      efforts={efforts}
      disabled={save.isPending}
      onProvider={(value) => {
        setProvider(value);
        if (value === DEFAULT && picked) pick(null);
      }}
      onModel={(value) => {
        // A new model starts on Auto: its efforts may differ.
        if (value !== NONE && value !== picked?.model_id) pick(value);
      }}
      onEffort={(value) => {
        if (picked?.model_id && value !== effort)
          pick(picked.model_id, (value || null) as ReasoningEffort | null);
      }}
    >
      <p>{`Default: ${defaultLabel(settings, current)}`}</p>
      {fallback ? <p className="text-foreground">{fallback}</p> : null}
      {hint ? <p>{hint}</p> : null}
    </RoleRow>
  );
}

/** Which model plans and which answers for the user. */
export function RoleSelects({ settings }: { settings: MySettings }) {
  return (
    <>
      {ROLES.map((role) => (
        <MyRoleRow
          // A saved pick (or a reload) starts the row afresh.
          key={`${role}:${settings[ROLE_FIELD[role]].picked?.model_id ?? DEFAULT}`}
          role={role}
          settings={settings}
        />
      ))}
    </>
  );
}

/** While users can't pick: what everyone runs with. */
export function DefaultsOnly({ settings }: { settings: MySettings }) {
  return (
    <div className="py-4 text-body">
      <p className="text-muted-foreground">
        Your administrator chooses the models.
      </p>
      <dl className="mt-2 flex flex-col gap-1 sm:flex-row sm:gap-6">
        {ROLES.map((role) => (
          <div key={role} className="flex gap-1.5">
            <dt className="text-muted-foreground">{`${ROLE_LABEL[role].title}:`}</dt>
            <dd className="text-foreground">
              {defaultLabel(settings, settings[ROLE_FIELD[role]])}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
