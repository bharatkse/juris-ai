"use client";

import { RefreshCw } from "lucide-react";
import { useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { useUnsavedChange } from "@/features/settings/unsaved-changes";

import type { Provider, UnavailableModel } from "../api";
import { apiKeyProblem, encryptCredential } from "../encrypt-credential";
import { checkMessage, errorMessage, timeAgo } from "../labels";
import {
  useKeyEncryptionLoader,
  useRecheckModel,
  useRemoveProviderKey,
  useSetProviderKey,
  useSyncProvider,
} from "../queries";

function keyState(provider: Provider): string {
  if (provider.key_entry === false)
    return provider.key_status === "ready"
      ? "Set by the server"
      : "API key not configured";
  if (provider.key_status === "invalid") return "Key invalid · Re-enter key";
  if (provider.key_status !== "ready") return "No key";
  return provider.api_key_fingerprint
    ? `••••${provider.api_key_fingerprint}`
    : "Set by the server";
}

function modelsLine(provider: Provider): string {
  const parts = [
    `${provider.ready_count} ${provider.ready_count === 1 ? "model" : "models"}`,
  ];
  if (provider.last_synced_at && !provider.last_sync_error)
    parts.push(`synced ${timeAgo(provider.last_synced_at)}`);
  return parts.join(" · ");
}

function UnavailableItem({ model }: { model: UnavailableModel }) {
  const recheck = useRecheckModel();
  return (
    <li
      className="flex flex-wrap items-center gap-x-2"
      data-model={model.model}
    >
      <span className="break-all text-foreground">{model.model}</span>
      <span>
        {model.status === "needs_check"
          ? "being checked"
          : checkMessage(model.status_detail)}
      </span>
      {model.status === "failed" ? (
        <Button
          size="sm"
          variant="ghost"
          className="h-auto px-1 py-0 text-caption underline underline-offset-2"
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
 * A hosted provider's shared key on one line: its state, add / replace /
 * remove, "Refresh models", and how many of its models can be picked.
 *
 * The key is typed into an uncontrolled password field and read from it
 * only on submit; the field is cleared at once, before the key is
 * encrypted to the server's transport key. The key is never in React
 * state, the query cache, a request body or storage: the request carries
 * the ciphertext only.
 */
export function KeyRow({ provider }: { provider: Provider }) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [encrypting, setEncrypting] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  // Whether the field holds text, never the text itself.
  const [typed, setTyped] = useState(false);
  useUnsavedChange(editing && typed);
  const loadKey = useKeyEncryptionLoader();
  const save = useSetProviderKey();
  const remove = useRemoveProviderKey();
  const sync = useSyncProvider();
  const name = provider.label;
  const busy = encrypting || save.isPending;
  const invalid = provider.key_status === "invalid";
  const stored = provider.api_key_fingerprint != null || invalid;
  const keyless = provider.key_status !== "ready";
  // false: the key lives on the server only (ANTHROPIC_API_KEY); no form.
  const keyEntry = provider.key_entry !== false;
  const unavailable = provider.unavailable;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const field = input.current;
    if (!field) return;
    const wrong = apiKeyProblem(field.value);
    if (wrong) {
      setProblem(wrong);
      return;
    }
    // Read once, clear the field before anything else can go wrong.
    const plaintext = field.value;
    field.value = "";
    setTyped(false);
    setProblem(null);
    setEncrypting(true);
    const body = await loadKey()
      .then((transport) =>
        encryptCredential(transport, provider.provider, plaintext),
      )
      .catch((error: unknown) => {
        setProblem(
          errorMessage(
            error,
            "The key couldn't be prepared for sending. Try again.",
          ),
        );
        return null;
      })
      .finally(() => setEncrypting(false));
    if (body === null) return;
    save.mutate(
      { provider: provider.provider, body },
      {
        onSuccess: () => {
          setEditing(false);
          toast.success(`${name} key saved.`);
        },
        onError: (error) =>
          setProblem(errorMessage(error, "The key could not be saved.")),
      },
    );
  }

  function cancel() {
    if (input.current) input.current.value = "";
    setTyped(false);
    setProblem(null);
    setEditing(false);
  }

  return (
    <div
      className="border-b border-border py-3 last:border-b-0"
      data-key-row={provider.provider}
    >
      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-4">
        <div className="flex items-baseline gap-3 sm:w-56 sm:shrink-0">
          <p className="text-body font-medium text-foreground">{name}</p>
          <p
            className={
              invalid
                ? "text-body text-danger"
                : "text-body text-muted-foreground"
            }
          >
            {keyState(provider)}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {editing || !keyEntry ? null : (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setEditing(true)}
            >
              {invalid ? "Re-enter" : stored ? "Replace" : "Add key"}
            </Button>
          )}
          {stored && keyEntry ? (
            <Button
              size="sm"
              variant="ghost"
              loading={remove.isPending}
              onClick={() => setConfirmRemove(true)}
            >
              Remove
            </Button>
          ) : null}
          {keyless ? null : (
            <Button
              size="sm"
              variant="ghost"
              loading={sync.isPending}
              onClick={() =>
                sync.mutate(provider.provider, {
                  onError: (error) =>
                    toast.error(
                      errorMessage(
                        error,
                        "The model list couldn't be fetched.",
                      ),
                    ),
                })
              }
            >
              <RefreshCw
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              Refresh models
            </Button>
          )}
        </div>
        {keyless ? null : (
          <p className="text-caption text-muted-foreground">
            {modelsLine(provider)}
          </p>
        )}
      </div>

      {keyEntry ? null : (
        <p className="mt-1 text-caption text-muted-foreground">
          {`Set on the server: ${provider.provider.toUpperCase()}_API_KEY. Not entered here.`}
        </p>
      )}

      {provider.last_sync_error && provider.last_synced_at ? (
        <p className="mt-1 text-caption text-danger">
          {`Sync failed ${timeAgo(provider.last_synced_at)}: ${checkMessage(provider.last_sync_error)}`}
        </p>
      ) : null}

      {unavailable.length && !keyless ? (
        <details className="mt-1 text-caption text-muted-foreground">
          <summary className="cursor-pointer select-none">
            {`+${unavailable.length} unavailable`}
          </summary>
          <ul
            aria-label={`${name} models that can't be picked`}
            className="mt-1 space-y-1 pl-4"
          >
            {unavailable.map((model) => (
              <UnavailableItem key={model.id} model={model} />
            ))}
          </ul>
        </details>
      ) : null}

      {editing ? (
        <form
          className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-start"
          onSubmit={submit}
        >
          <div className="flex-1">
            <label htmlFor={`${id}-key`} className="sr-only">
              {`${name} API key`}
            </label>
            <Input
              id={`${id}-key`}
              ref={input}
              type="password"
              name={`${provider.provider}-api-key`}
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="off"
              spellCheck={false}
              placeholder={`Paste the ${name} API key`}
              aria-invalid={problem ? true : undefined}
              aria-describedby={`${id}-help`}
              onInput={(event) => setTyped(event.currentTarget.value !== "")}
              disabled={busy}
              data-1p-ignore
              data-lpignore="true"
            />
            <p
              id={`${id}-help`}
              className="mt-1 text-caption text-muted-foreground"
            >
              Sent encrypted and stored encrypted. Only its last 4 characters
              are ever shown.
            </p>
          </div>
          <div className="flex gap-2">
            <Button type="submit" size="sm" loading={busy}>
              Save
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={cancel}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : null}

      {problem ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {problem}
        </p>
      ) : null}
      {remove.error ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {errorMessage(remove.error, "The key could not be removed.")}
        </p>
      ) : null}

      <ConfirmDialog
        open={confirmRemove}
        onOpenChange={setConfirmRemove}
        title={`Remove the ${name} key?`}
        description="Everyone's models on this provider stop working until a key is added again; their questions use the local model meanwhile."
        confirmLabel="Remove"
        loading={remove.isPending}
        onConfirm={() => {
          setConfirmRemove(false);
          remove.mutate(provider.provider, {
            onSuccess: () => toast.success(`${name} key removed.`),
          });
        }}
      />
    </div>
  );
}
