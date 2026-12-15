"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import type { SystemSetting } from "@/features/system-settings/api";
import {
  useSystemSettings,
  useUpdateSystemSetting,
} from "@/features/system-settings/queries";

import type { ProviderModels } from "../api";
import {
  allowed,
  countAllowed,
  everything,
  isAllowlist,
  normalized,
  toggled,
  type Allowlist,
} from "../allowlist";
import { errorMessage, PROVIDER_LABEL } from "../labels";
import { useLLMSettings } from "../queries";

const OVERRIDES = "llm.user_overrides_enabled";
const API_KEYS = "llm.user_api_keys_enabled";
const ALLOWED = "llm.user_allowed_models";

const FLAGS = [
  {
    key: OVERRIDES,
    label: "Users choose their own models",
    description:
      "Each user may pick the model for planning and for answers. Off: their choices are kept but not used.",
  },
  {
    key: API_KEYS,
    label: "Users add their own API keys",
    description:
      "Each user may add their own provider keys. Questions answered with them don't count toward their allowance. Off: their keys are kept but not used.",
  },
] as const;

function Flag({
  setting,
  label,
  description,
}: {
  setting: SystemSetting;
  label: string;
  description: string;
}) {
  const update = useUpdateSystemSetting();
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="border-b border-border py-4" data-setting={setting.key}>
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0 flex-1">
          <p className="text-body font-medium text-foreground">{label}</p>
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            {description}
          </p>
          {setting.locked ? (
            <div className="mt-2">
              <Badge tone="warning">Locked</Badge>
            </div>
          ) : null}
        </div>
        <Switch
          checked={setting.value === true}
          disabled={setting.locked || update.isPending}
          label={label}
          onCheckedChange={(checked) => {
            setError(null);
            update.mutate(
              { key: setting.key, value: checked, version: setting.version },
              {
                onSuccess: () =>
                  toast.success(`${label}: ${checked ? "on" : "off"}.`),
                onError: (failure) =>
                  setError(
                    errorMessage(
                      failure,
                      "admin",
                      "The setting could not be saved.",
                    ),
                  ),
              },
            );
          }}
        />
      </div>
      {error ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function AllowedModels({
  setting,
  catalog,
}: {
  setting: SystemSetting;
  catalog: readonly ProviderModels[];
}) {
  const saved: Allowlist = isAllowlist(setting.value) ? setting.value : null;
  const [draft, setDraft] = useState<Allowlist>(saved);
  const [error, setError] = useState<string | null>(null);
  const update = useUpdateSystemSetting();
  const busy = update.isPending;
  const disabled = setting.locked || busy;
  const changed =
    JSON.stringify(draft === null ? null : normalized(draft, catalog)) !==
    JSON.stringify(saved === null ? null : normalized(saved, catalog));

  function save() {
    setError(null);
    const onError = (failure: unknown) =>
      setError(
        errorMessage(
          failure,
          "admin",
          "The allowed models could not be saved.",
        ),
      );
    // null: every model. Written, not reset: a reset would bring back the
    // deployment's own list, if it has one.
    update.mutate(
      {
        key: setting.key,
        value: draft === null ? null : normalized(draft, catalog),
        version: setting.version,
      },
      { onSuccess: () => toast.success("Allowed models saved."), onError },
    );
  }

  return (
    <div className="py-4" data-setting={setting.key}>
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0 flex-1">
          <p className="text-body font-medium text-foreground">Every model</p>
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            Users may choose any model a role can use. Turn off to pick which.
          </p>
          {setting.locked ? (
            <div className="mt-2">
              <Badge tone="warning">Locked</Badge>
            </div>
          ) : null}
        </div>
        <Switch
          checked={draft === null}
          disabled={disabled}
          label="Every model"
          onCheckedChange={(checked) =>
            setDraft(checked ? null : (saved ?? everything(catalog)))
          }
        />
      </div>

      {draft === null ? null : (
        <fieldset disabled={disabled} className="mt-4 min-w-0 space-y-4">
          <legend className="sr-only">Models users may choose</legend>
          {catalog.map((entry) => (
            <div key={entry.provider}>
              <p className="text-caption font-medium text-muted-foreground">
                {PROVIDER_LABEL[entry.provider]}
              </p>
              {entry.models.length === 0 ? (
                <p className="mt-1 text-body text-muted-foreground">
                  No models.
                </p>
              ) : (
                <ul className="mt-1 grid gap-1 sm:grid-cols-2">
                  {entry.models.map((model) => (
                    <li key={model.id}>
                      <label className="flex min-w-0 items-center gap-2 break-all text-body">
                        <input
                          type="checkbox"
                          className="size-4 accent-foreground"
                          checked={allowed(draft, entry.provider, model.id)}
                          onChange={(event) =>
                            setDraft(
                              toggled(
                                draft,
                                entry.provider,
                                model.id,
                                event.target.checked,
                              ),
                            )
                          }
                        />
                        {model.id}
                      </label>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
          {countAllowed(normalized(draft, catalog)) === 0 ? (
            <p className="text-body text-muted-foreground">
              No model is ticked: users can&apos;t choose their own, and use the
              defaults.
            </p>
          ) : null}
        </fieldset>
      )}

      <div className="mt-4 flex justify-end gap-2">
        {changed ? (
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => setDraft(saved)}
          >
            Undo changes
          </Button>
        ) : null}
        <Button
          size="sm"
          variant="outline"
          disabled={disabled || !changed}
          loading={busy}
          onClick={save}
        >
          Save allowed models
        </Button>
      </div>
      {error ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** Whether users may choose their own models and keys, and which models. */
export function UserAccess() {
  const settings = useSystemSettings();
  const defaults = useLLMSettings();

  if (settings.isError || defaults.isError) {
    return (
      <p role="alert" className="py-4 text-body text-danger">
        These settings could not be loaded.
      </p>
    );
  }
  if (!settings.data || !defaults.data) {
    return <p className="py-4 text-body text-muted-foreground">Loading…</p>;
  }
  const byKey = new Map(settings.data.map((setting) => [setting.key, setting]));
  const allowedSetting = byKey.get(ALLOWED);

  return (
    <>
      {FLAGS.map((flag) => {
        const setting = byKey.get(flag.key);
        return setting ? (
          <Flag
            key={flag.key}
            setting={setting}
            label={flag.label}
            description={flag.description}
          />
        ) : null;
      })}
      {allowedSetting ? (
        <AllowedModels
          key={`${allowedSetting.version}-${JSON.stringify(allowedSetting.value)}`}
          setting={allowedSetting}
          catalog={defaults.data.providers}
        />
      ) : null}
    </>
  );
}
