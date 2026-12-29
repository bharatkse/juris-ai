"use client";

import { toast } from "sonner";

import { useCapabilities } from "@/features/capabilities/queries";
import { cn } from "@/lib/utils";

import { errorMessage, myModelName } from "../labels";
import { useMySettings, useSetRole } from "../queries";
import { defaultLabel } from "./role-selects";

const DEFAULT = "default";

/**
 * The answer model, picked from the composer: the same choice as Settings →
 * Models → Answer model (`PUT /me/settings/llm/roles/query`), saved at once
 * and used from the next question. Shown only while users may pick their own
 * models; Settings keeps the provider-first form, the effort and the details.
 */
export function ComposerModelPicker({
  disabled = false,
}: {
  disabled?: boolean;
}) {
  const capabilities = useCapabilities();
  const allowed = capabilities.data?.llm_user_overrides === true;
  const settings = useMySettings(allowed);
  const save = useSetRole();
  const data = settings.data;
  if (!allowed || !data?.overrides_enabled) return null;

  const answer = data.answer;
  const picked = answer.picked ?? null;
  const value = picked?.model_id ?? DEFAULT;
  const groups = data.providers
    .filter((provider) => provider.usable)
    .map((provider) => ({
      provider,
      models: (data.models_by_provider[provider.provider] ?? []).filter(
        (model) => model.selectable !== false && model.roles.includes("query"),
      ),
    }))
    .filter((group) => group.models.length > 0);
  const listed = groups.some((group) =>
    group.models.some((model) => model.id === value),
  );

  return (
    <select
      aria-label="Answer model"
      title="Answer model"
      value={value}
      disabled={disabled || save.isPending}
      onChange={(event) => {
        const next = event.target.value;
        save.mutate(
          {
            role: "query",
            modelId: next === DEFAULT ? null : next,
            // A new model starts on Auto, as in Settings.
            reasoningEffort: null,
          },
          {
            onSuccess: () =>
              toast.success(
                "Answer model saved. It applies from your next question.",
              ),
            onError: (error) =>
              toast.error(
                errorMessage(error, "Your choice could not be saved."),
              ),
          },
        );
      }}
      className={cn(
        "h-8 min-w-0 max-w-[12rem] truncate rounded-md border border-transparent bg-transparent px-2 text-caption text-muted-foreground transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 sm:max-w-[16rem]",
      )}
    >
      <option
        value={DEFAULT}
      >{`Default · ${defaultLabel(data, answer)}`}</option>
      {picked && !listed ? (
        <option value={value} disabled>
          {`${myModelName(data, picked)} (unavailable)`}
        </option>
      ) : null}
      {groups.map(({ provider, models }) => (
        <optgroup key={provider.provider} label={provider.label}>
          {models.map((model) => (
            <option key={model.id} value={model.id}>
              {model.is_latest ? `${model.label} · Latest` : model.label}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}
