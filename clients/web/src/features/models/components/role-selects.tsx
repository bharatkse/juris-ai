"use client";

import { useId } from "react";
import { toast } from "sonner";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Select } from "@/components/ui/select";

import type { MyRole, MySettings, RoleName } from "../api";
import {
  errorMessage,
  FALLBACK_MESSAGE,
  LOCAL_HINT,
  modelName,
  PROVIDER_LABELS,
  ROLE_FIELD,
  ROLE_LABEL,
  ROLES,
} from "../labels";
import { useSetRole } from "../queries";

/** The value the select uses for "follow the global default" (null). */
const FOLLOW_DEFAULT = "";

function defaultLabel(role: MyRole): string {
  const name = modelName(
    PROVIDER_LABELS,
    role.default.provider,
    role.default.model,
  );
  return `Default: ${name}${role.default_is_latest ? " (latest)" : ""}`;
}

/** What runs, when the first choice can't be used: one line, why and what. */
function fallbackLine(role: MyRole): string | null {
  const reason = role.fallback_reason;
  if (!reason) return null;
  const runs = modelName(
    PROVIDER_LABELS,
    role.effective.provider,
    role.effective.model,
  );
  const what = role.picked_model_id ? "Your pick" : "The default";
  return `${what} can't be used now: ${FALLBACK_MESSAGE[reason]}. ${runs} is used instead.`;
}

function RoleSelect({
  role,
  settings,
}: {
  role: RoleName;
  settings: MySettings;
}) {
  const id = useId();
  const save = useSetRole();
  const { title, description } = ROLE_LABEL[role];
  const current = settings[ROLE_FIELD[role]];
  const picked = current.picked_model_id ?? FOLLOW_DEFAULT;
  // A pick that can't be used now isn't offered: keep it in the list, so the
  // select shows what was chosen.
  const stale =
    picked !== FOLLOW_DEFAULT &&
    !settings.models.some((model) => model.id === picked);
  const fallback = fallbackLine(current);

  return (
    <div
      className="border-b border-border py-4 last:border-b-0"
      data-role={role}
    >
      <label htmlFor={id} className="text-body font-medium text-foreground">
        {title}
      </label>
      <p className="mt-1 text-body leading-6 text-muted-foreground">
        {description}
      </p>
      <Select
        id={id}
        className="mt-2 w-full sm:w-[28rem]"
        value={picked}
        disabled={save.isPending}
        aria-describedby={`${id}-hint`}
        onChange={(event) => {
          const value = event.target.value;
          save.mutate(
            { role, modelId: value === FOLLOW_DEFAULT ? null : value },
            {
              onSuccess: () =>
                toast.success(
                  `${title} model saved. It applies from your next question.`,
                ),
              onError: (error) =>
                toast.error(
                  errorMessage(error, "Your choice could not be saved."),
                ),
            },
          );
        }}
      >
        <option value={FOLLOW_DEFAULT}>{defaultLabel(current)}</option>
        {stale ? (
          <option value={picked} disabled>
            Your pick (not available)
          </option>
        ) : null}
        {settings.models.map((model) => (
          <option key={model.id} value={model.id}>
            {`${modelName(PROVIDER_LABELS, model.provider, model.model)}${model.is_latest ? " · Latest" : ""}`}
          </option>
        ))}
      </Select>
      <div id={`${id}-hint`}>
        {fallback ? (
          <Alert tone="warning" className="mt-3">
            <AlertDescription>{fallback}</AlertDescription>
          </Alert>
        ) : null}
        {current.effective.provider === "local" ? (
          <p className="mt-2 text-caption text-muted-foreground">
            {LOCAL_HINT}
          </p>
        ) : null}
      </div>
    </div>
  );
}

/** Which model plans and which answers for the user. */
export function RoleSelects({ settings }: { settings: MySettings }) {
  return (
    <>
      {ROLES.map((role) => (
        <RoleSelect key={role} role={role} settings={settings} />
      ))}
    </>
  );
}
