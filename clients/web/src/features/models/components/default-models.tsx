"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";

import type { LLMRole, ProviderModels, RoleName } from "../api";
import { errorMessage, ROLE_LABEL, ROLES } from "../labels";
import { useLLMSettings, useUpdateLLMRole } from "../queries";
import { RoleForm, roleKey } from "./role-form";

const SOURCE_LABEL: Record<LLMRole["source"], string> = {
  db: "Set here",
  env: "Deployment setting",
  default: "Built-in default",
};

function DefaultRole({
  name,
  role,
  providers,
}: {
  name: RoleName;
  role: LLMRole;
  providers: readonly ProviderModels[];
}) {
  const update = useUpdateLLMRole();
  const [error, setError] = useState<string | null>(null);
  const { title, description } = ROLE_LABEL[name];

  return (
    <div
      className="border-b border-border py-4 last:border-b-0"
      data-role={name}
    >
      <p className="text-body font-medium text-foreground">{title}</p>
      <p className="mt-1 text-body leading-6 text-muted-foreground">
        {description}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <Badge>{SOURCE_LABEL[role.source]}</Badge>
        {role.locked ? <Badge tone="warning">Locked</Badge> : null}
      </div>
      <RoleForm
        key={roleKey(role, role.version)}
        label={title}
        initial={role}
        version={role.version}
        providers={providers}
        disabled={role.locked}
        saving={update.isPending}
        onSubmit={(body) => {
          setError(null);
          update.mutate(
            { role: name, body },
            {
              onSuccess: () =>
                toast.success(
                  `${title} model saved. It applies from the next question.`,
                ),
              onError: (failure) =>
                setError(
                  errorMessage(
                    failure,
                    "admin",
                    "The model could not be saved.",
                  ),
                ),
            },
          );
        }}
      />
      {error ? (
        <p role="alert" className="text-body text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** The models every user's questions run with, unless they choose their own. */
export function DefaultModels() {
  const settings = useLLMSettings();

  if (settings.isError) {
    return (
      <p role="alert" className="py-4 text-body text-danger">
        The default models could not be loaded.
      </p>
    );
  }
  if (!settings.data)
    return <p className="py-4 text-body text-muted-foreground">Loading…</p>;
  const data = settings.data;
  return (
    <>
      {ROLES.map((name) => (
        <DefaultRole
          key={name}
          name={name}
          role={data[name]}
          providers={data.providers}
        />
      ))}
    </>
  );
}
