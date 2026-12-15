"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";

import type { ProviderModels, RoleName, UserLLMRole } from "../api";
import { errorMessage, PROVIDER_LABEL, ROLE_LABEL, ROLES } from "../labels";
import { useDeleteMyRole, useMyLLMSettings, useSetMyRole } from "../queries";
import { RoleForm, roleKey } from "./role-form";

const SOURCE_LABEL: Record<UserLLMRole["source"], string> = {
  user: "Your choice",
  global: "Default",
  env: "Default",
};

function fallbackReason(role: UserLLMRole): string | null {
  const choice = role.choice;
  if (!choice || !role.fallback_reason) return null;
  return role.fallback_reason === "no_key"
    ? `No ${PROVIDER_LABEL[choice.provider]} API key is available to you.`
    : `${choice.model} can no longer be chosen.`;
}

function MyRole({
  name,
  role,
  providers,
}: {
  name: RoleName;
  role: UserLLMRole;
  providers: readonly ProviderModels[];
}) {
  const save = useSetMyRole();
  const drop = useDeleteMyRole();
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { title, description } = ROLE_LABEL[name];
  const saved = role.choice ?? null;
  const own = saved !== null || editing;
  const reason = fallbackReason(role);

  function switchToDefault() {
    setError(null);
    if (saved === null) {
      setEditing(false);
      return;
    }
    drop.mutate(
      { role: name, version: role.version },
      {
        onSuccess: () => {
          setEditing(false);
          toast.success(`${title}: using the default again.`);
        },
        onError: (failure) =>
          setError(
            errorMessage(failure, "me", "Your choice could not be removed."),
          ),
      },
    );
  }

  return (
    <div
      className="border-b border-border py-4 last:border-b-0"
      data-role={name}
    >
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0 flex-1">
          <p className="text-body font-medium text-foreground">{title}</p>
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            {description}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <Badge>{`${PROVIDER_LABEL[role.effective.provider]} · ${role.effective.model}`}</Badge>
            <Badge tone={reason ? "warning" : "muted"}>
              {reason ? "Using the default" : SOURCE_LABEL[role.source]}
            </Badge>
          </div>
        </div>
        <Switch
          checked={own}
          disabled={save.isPending || drop.isPending}
          label={`Choose my own ${title.toLowerCase()} model`}
          onCheckedChange={(checked) =>
            checked ? setEditing(true) : switchToDefault()
          }
        />
      </div>

      {reason ? (
        <Alert tone="warning" className="mt-3">
          <AlertTitle>
            Your selection isn&apos;t available: using the default.
          </AlertTitle>
          <AlertDescription>{reason}</AlertDescription>
        </Alert>
      ) : null}

      {own ? (
        <RoleForm
          key={roleKey(saved ?? role.effective, role.version)}
          label={title}
          initial={saved ?? role.effective}
          version={saved === null ? 0 : role.version}
          providers={providers}
          saving={save.isPending}
          submitLabel={saved === null ? "Use this model" : "Save"}
          onCancel={saved === null ? () => setEditing(false) : undefined}
          onSubmit={(body) => {
            setError(null);
            save.mutate(
              { role: name, body },
              {
                onSuccess: (settings) => {
                  setEditing(false);
                  toast.success(
                    settings[name].fallback_reason
                      ? `${title}: saved, but the default is used for now.`
                      : `${title} model saved. It applies from your next question.`,
                  );
                },
                onError: (failure) =>
                  setError(
                    errorMessage(
                      failure,
                      "me",
                      "Your choice could not be saved.",
                    ),
                  ),
              },
            );
          }}
        />
      ) : null}
      {error ? (
        <p role="alert" className="text-body text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** The models the user's questions run with, and their own choice per role. */
export function MyModels() {
  const settings = useMyLLMSettings();

  if (settings.isError) {
    return (
      <p role="alert" className="py-4 text-body text-danger">
        {errorMessage(
          settings.error,
          "me",
          "Your model settings could not be loaded.",
        )}
      </p>
    );
  }
  if (!settings.data)
    return <p className="py-4 text-body text-muted-foreground">Loading…</p>;
  const data = settings.data;
  return (
    <>
      {ROLES.map((name) => (
        <MyRole
          key={name}
          name={name}
          role={data[name]}
          providers={data.providers}
        />
      ))}
    </>
  );
}
