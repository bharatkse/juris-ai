"use client";

import { useId } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import type { Provider, ProviderModel } from "../api";
import { checkMessage, errorMessage, STATUS_LABEL } from "../labels";
import { useRecheckModel, useSyncProvider } from "../queries";
import { SharedKey } from "./shared-key";

const WHEN = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function syncLine(provider: Provider): string {
  if (!provider.last_synced_at)
    return "The model list hasn't been fetched yet.";
  const when = WHEN.format(new Date(provider.last_synced_at));
  return provider.last_sync_error
    ? `The last fetch (${when}) failed: ${checkMessage(provider.last_sync_error)} The list below is from before.`
    : `Model list fetched ${when}.`;
}

function ModelRow({ model }: { model: ProviderModel }) {
  const recheck = useRecheckModel();
  return (
    <li
      className="flex flex-col gap-2 border-b border-border py-3 last:border-b-0 sm:flex-row sm:items-start sm:justify-between"
      data-model={model.model}
    >
      <div className="min-w-0 flex-1">
        <p className="break-all text-body text-foreground">{model.model}</p>
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          {model.is_latest ? <Badge>Latest</Badge> : null}
          <Badge tone={model.status === "ready" ? "muted" : "warning"}>
            {STATUS_LABEL[model.status]}
          </Badge>
        </div>
        {model.status === "failed" ? (
          <p className="mt-1 text-body text-danger">
            {checkMessage(model.status_detail)}
          </p>
        ) : null}
      </div>
      {model.status !== "retired" && model.status !== "needs_check" ? (
        <Button
          size="sm"
          variant="ghost"
          className="shrink-0"
          loading={recheck.isPending}
          onClick={() =>
            recheck.mutate(model.id, {
              onError: (error) =>
                toast.error(
                  errorMessage(error, "The model couldn't be checked again."),
                ),
            })
          }
        >
          Re-check
        </Button>
      ) : null}
    </li>
  );
}

/**
 * One provider, for whoever may manage settings: its shared key (hosted
 * providers), and the models it offers, fetched from the provider itself
 * and checked in the background. Read-only: there is nothing to add.
 */
export function ProviderSection({ provider }: { provider: Provider }) {
  const headingId = useId();
  const sync = useSyncProvider();
  const keyless = provider.needs_key && provider.key_status !== "ready";
  // Retired models are kept for a pick to say why; listed last.
  const models = [...provider.models].sort(
    (a, b) => Number(a.status === "retired") - Number(b.status === "retired"),
  );

  return (
    <section
      aria-labelledby={headingId}
      className="space-y-3"
      data-provider-section={provider.provider}
    >
      <h2 id={headingId} className="text-h2 font-semibold">
        {provider.label}
      </h2>
      <div className="rounded-lg border border-border bg-surface px-4 pb-4">
        {provider.needs_key ? <SharedKey provider={provider} /> : null}
        <div className="flex flex-col gap-2 pt-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <p className="text-body font-medium text-foreground">Models</p>
            <p
              className={
                provider.last_sync_error
                  ? "mt-1 text-body text-danger"
                  : "mt-1 text-body text-muted-foreground"
              }
            >
              {syncLine(provider)}
            </p>
          </div>
          <Button
            size="sm"
            variant="outline"
            className="shrink-0"
            disabled={keyless}
            loading={sync.isPending}
            onClick={() =>
              sync.mutate(provider.provider, {
                onError: (error) =>
                  toast.error(
                    errorMessage(error, "The model list couldn't be fetched."),
                  ),
              })
            }
          >
            Refresh models
          </Button>
        </div>
        {models.length ? (
          <ul aria-label={`${provider.label} models`}>
            {models.map((model) => (
              <ModelRow key={model.id} model={model} />
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-body text-muted-foreground">
            {keyless
              ? "Add a key to see this provider's models."
              : "No models yet."}
          </p>
        )}
        <p className="mt-3 text-caption text-muted-foreground">
          Every model is listed by{" "}
          <a
            href={provider.models_url}
            target="_blank"
            rel="noreferrer noopener"
            className="underline underline-offset-2"
          >
            {provider.label}
          </a>
          . New ones are checked automatically before they can be picked.
        </p>
      </div>
    </section>
  );
}
