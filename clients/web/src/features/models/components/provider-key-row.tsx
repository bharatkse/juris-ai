"use client";

import { useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";

import type { KeyedProvider, Scope } from "../api";
import { apiKeyProblem, encryptCredential } from "../encrypt-credential";
import { errorMessage, PROVIDER_LABEL, testResultMessage } from "../labels";
import {
  useCredentialKeyLoader,
  useSetProviderKey,
  useTestProviderKey,
} from "../queries";

export interface KeyStatus {
  /** A stored key here (the admin's global one, or the user's own). */
  stored: boolean;
  fingerprint: string | null | undefined;
  updatedAt: string | null | undefined;
  /** Send back with a replace or remove. */
  version: number;
  /** One line on what calls use now. */
  summary: string;
  /** Whether a test has a key to try. */
  testable: boolean;
}

const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/**
 * One provider's key: its status, and add/replace, test and remove.
 *
 * The key is typed into an uncontrolled password field and read from it
 * only on submit; the field is cleared at once, before the key is
 * encrypted to the server's transport key. The key is never in React
 * state, the query cache, a request body or storage: the request carries
 * the ciphertext only.
 */
export function ProviderKeyRow({
  scope,
  provider,
  status,
  removing,
  onRemove,
  removeTitle,
  removeDescription,
  canStore,
}: {
  scope: Scope;
  provider: KeyedProvider;
  status: KeyStatus;
  removing: boolean;
  onRemove: () => void;
  removeTitle: string;
  removeDescription: string;
  /** Keys can be saved on this deployment; without, only test and remove. */
  canStore: boolean;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [encrypting, setEncrypting] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const loadKey = useCredentialKeyLoader(scope);
  const save = useSetProviderKey(scope);
  const test = useTestProviderKey(scope);
  const name = PROVIDER_LABEL[provider];
  const busy = encrypting || save.isPending;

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
        encryptCredential(transport, provider, plaintext, status.version),
      )
      .catch((error: unknown) => {
        setProblem(
          errorMessage(
            error,
            scope,
            "The key couldn't be prepared for sending. Try again.",
          ),
        );
        return null;
      })
      .finally(() => setEncrypting(false));
    if (body === null) return;
    save.mutate(
      { provider, body },
      {
        onSuccess: () => {
          setEditing(false);
          test.reset();
          toast.success(`${name} key saved.`);
        },
        onError: (error) =>
          setProblem(errorMessage(error, scope, "The key could not be saved.")),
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
      className="border-b border-border py-4 last:border-b-0"
      data-provider-key={provider}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-8">
        <div className="min-w-0 flex-1">
          <p className="text-body font-medium text-foreground">{name}</p>
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            {status.summary}
          </p>
          {status.stored && status.fingerprint ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <Badge>{`Ends in ${status.fingerprint}`}</Badge>
              {status.updatedAt ? (
                <Badge>{`Added ${DATE.format(new Date(status.updatedAt))}`}</Badge>
              ) : null}
            </div>
          ) : null}
        </div>
        <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
          {editing ? null : (
            <Button
              size="sm"
              variant="outline"
              disabled={!canStore}
              onClick={() => setEditing(true)}
            >
              {status.stored ? "Replace key" : "Add key"}
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            disabled={!status.testable}
            loading={test.isPending}
            onClick={() => test.mutate(provider)}
          >
            Test
          </Button>
          {status.stored ? (
            <Button
              size="sm"
              variant="ghost"
              loading={removing}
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
              name={`${provider}-api-key`}
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="off"
              spellCheck={false}
              placeholder={`Paste your ${name} API key`}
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
          {errorMessage(test.error, scope, "The key could not be tested.")}
        </p>
      ) : null}

      <ConfirmDialog
        open={confirmRemove}
        onOpenChange={setConfirmRemove}
        title={removeTitle}
        description={removeDescription}
        confirmLabel="Remove"
        loading={removing}
        onConfirm={() => {
          setConfirmRemove(false);
          test.reset();
          onRemove();
        }}
      />
    </div>
  );
}
