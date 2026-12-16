"use client";

import { useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";

import type { Provider } from "../api";
import { apiKeyProblem, encryptCredential } from "../encrypt-credential";
import { errorMessage, testResultMessage } from "../labels";
import {
  useKeyEncryptionLoader,
  useRemoveProviderKey,
  useSetProviderKey,
  useTestProviderKey,
} from "../queries";

const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

function summary(provider: Provider): string {
  if (provider.key_status === "invalid")
    return "The saved key can't be read any more. Enter it again.";
  if (provider.key_status === "ready")
    return provider.from_env
      ? "Set by the server. A key saved here takes its place."
      : "Everyone's models on this provider use this key.";
  return "No key yet. Models on this provider can't be used until one is added.";
}

/**
 * A provider's shared key, for whoever may manage settings: its state, and
 * add/replace, test and remove.
 *
 * The key is typed into an uncontrolled password field and read from it
 * only on submit; the field is cleared at once, before the key is
 * encrypted to the server's transport key. The key is never in React
 * state, the query cache, a request body or storage: the request carries
 * the ciphertext only.
 */
export function SharedKey({ provider }: { provider: Provider }) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [encrypting, setEncrypting] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const loadKey = useKeyEncryptionLoader();
  const save = useSetProviderKey();
  const remove = useRemoveProviderKey();
  const test = useTestProviderKey();
  const name = provider.label;
  const busy = encrypting || save.isPending;
  const stored =
    provider.api_key_fingerprint != null || provider.key_status === "invalid";

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const field = input.current;
    if (!field) return;
    const invalid = apiKeyProblem(field.value);
    if (invalid) {
      setProblem(invalid);
      return;
    }
    // Read once, clear the field before anything else can go wrong.
    const plaintext = field.value;
    field.value = "";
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
          test.reset();
          toast.success(`${name} key saved.`);
        },
        onError: (error) =>
          setProblem(errorMessage(error, "The key could not be saved.")),
      },
    );
  }

  function cancel() {
    if (input.current) input.current.value = "";
    setProblem(null);
    setEditing(false);
  }

  return (
    <div
      className="border-b border-border py-4"
      data-shared-key={provider.provider}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-8">
        <div className="min-w-0 flex-1">
          <p className="text-body font-medium text-foreground">Shared key</p>
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            {summary(provider)}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {provider.key_status === "invalid" ? (
              <Badge tone="warning">Needs to be entered again</Badge>
            ) : null}
            {provider.api_key_fingerprint ? (
              <Badge>{`Ends in ${provider.api_key_fingerprint}`}</Badge>
            ) : null}
            {provider.updated_at ? (
              <Badge>{`Added ${DATE.format(new Date(provider.updated_at))}`}</Badge>
            ) : null}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
          {editing ? null : (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setEditing(true)}
            >
              {stored ? "Replace key" : "Add key"}
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            disabled={provider.key_status !== "ready"}
            loading={test.isPending}
            onClick={() => test.mutate(provider.provider)}
          >
            Test
          </Button>
          {stored ? (
            <Button
              size="sm"
              variant="ghost"
              loading={remove.isPending}
              onClick={() => setConfirmRemove(true)}
            >
              Remove
            </Button>
          ) : null}
        </div>
      </div>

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
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={cancel}
            >
              Cancel
            </Button>
            <Button type="submit" size="sm" loading={busy}>
              Save key
            </Button>
          </div>
        </form>
      ) : null}

      {problem ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {problem}
        </p>
      ) : null}
      {test.data ? (
        <p
          role="status"
          className={
            test.data.ok
              ? "mt-2 text-body text-muted-foreground"
              : "mt-2 text-body text-danger"
          }
        >
          {testResultMessage(test.data)}
        </p>
      ) : null}
      {test.error ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {errorMessage(test.error, "The key could not be tested.")}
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
          test.reset();
          remove.mutate(provider.provider, {
            onSuccess: () => toast.success(`${name} key removed.`),
          });
        }}
      />
    </div>
  );
}
