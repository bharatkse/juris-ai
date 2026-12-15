"use client";

import { useState } from "react";
import { toast } from "sonner";

import type { UserProviderKey } from "../api";
import { errorMessage, PROVIDER_LABEL } from "../labels";
import { useDeleteMyProviderKey, useMyProviderKeys } from "../queries";
import { ProviderKeyRow, type KeyStatus } from "./provider-key-row";

function summary(key: UserProviderKey): string {
  if (key.has_own_key) {
    return "Your questions use your key. They don't count toward your allowance.";
  }
  return key.global_available
    ? "You use the shared key; that use counts toward your allowance."
    : "No key is available to you for this provider.";
}

function status(key: UserProviderKey): KeyStatus {
  return {
    stored: key.has_own_key,
    fingerprint: key.api_key_fingerprint,
    updatedAt: key.updated_at,
    version: key.version,
    summary: summary(key),
    testable: key.has_own_key || key.global_available,
  };
}

/** The user's own provider keys. */
export function MyKeys({ canStore }: { canStore: boolean }) {
  const keys = useMyProviderKeys();
  const remove = useDeleteMyProviderKey();
  const [error, setError] = useState<string | null>(null);

  if (keys.isError) {
    return (
      <p role="alert" className="py-4 text-body text-danger">
        {errorMessage(keys.error, "me", "Your keys could not be loaded.")}
      </p>
    );
  }
  if (!keys.data)
    return <p className="py-4 text-body text-muted-foreground">Loading…</p>;

  return (
    <>
      {keys.data.map((key) => {
        const name = PROVIDER_LABEL[key.provider];
        return (
          <ProviderKeyRow
            key={key.provider}
            scope="me"
            provider={key.provider}
            status={status(key)}
            canStore={canStore}
            removing={
              remove.isPending && remove.variables?.provider === key.provider
            }
            removeTitle={`Remove your ${name} key?`}
            removeDescription={
              key.global_available
                ? "Your questions use the shared key from now on, and count toward your allowance."
                : "No other key is available for this provider: a model you chose on it falls back to the default."
            }
            onRemove={() => {
              setError(null);
              remove.mutate(
                { provider: key.provider, version: key.version },
                {
                  onSuccess: () =>
                    toast.success(`Your ${name} key was removed.`),
                  onError: (failure) =>
                    setError(
                      errorMessage(
                        failure,
                        "me",
                        "Your key could not be removed.",
                      ),
                    ),
                },
              );
            }}
          />
        );
      })}
      {error ? (
        <p role="alert" className="pb-4 text-body text-danger">
          {error}
        </p>
      ) : null}
    </>
  );
}
