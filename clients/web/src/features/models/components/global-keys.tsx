"use client";

import { useState } from "react";
import { toast } from "sonner";

import type { ProviderCredential } from "../api";
import { errorMessage, PROVIDER_LABEL } from "../labels";
import {
  useDeleteProviderCredential,
  useProviderCredentials,
} from "../queries";
import { ProviderKeyRow, type KeyStatus } from "./provider-key-row";

function summary(credential: ProviderCredential): string {
  if (credential.source === "db")
    return "Used for everyone who has no key of their own.";
  if (credential.source === "env") {
    return "Using the key the deployment was started with. A key added here replaces it.";
  }
  return "No key: calls to this provider fail until one is added.";
}

function status(credential: ProviderCredential): KeyStatus {
  return {
    stored: credential.source === "db",
    fingerprint: credential.fingerprint,
    updatedAt: credential.updated_at,
    version: credential.version,
    summary: summary(credential),
    testable: credential.configured,
  };
}

/** The shared provider keys (an admin's), with the deployment's as fallback. */
export function GlobalKeys({ canStore }: { canStore: boolean }) {
  const credentials = useProviderCredentials();
  const remove = useDeleteProviderCredential();
  const [error, setError] = useState<string | null>(null);

  if (credentials.isError) {
    return (
      <p role="alert" className="py-4 text-body text-danger">
        The provider keys could not be loaded.
      </p>
    );
  }
  if (!credentials.data)
    return <p className="py-4 text-body text-muted-foreground">Loading…</p>;

  return (
    <>
      {credentials.data.map((credential) => {
        const name = PROVIDER_LABEL[credential.provider];
        return (
          <ProviderKeyRow
            key={credential.provider}
            scope="admin"
            provider={credential.provider}
            status={status(credential)}
            canStore={canStore}
            removing={
              remove.isPending &&
              remove.variables?.provider === credential.provider
            }
            removeTitle={`Remove the ${name} key?`}
            removeDescription="Calls fall back to the key the deployment was started with, if it has one. Removing is refused while a model uses this provider and no other key would be left."
            onRemove={() => {
              setError(null);
              remove.mutate(
                { provider: credential.provider, version: credential.version },
                {
                  onSuccess: () => toast.success(`${name} key removed.`),
                  onError: (failure) =>
                    setError(
                      errorMessage(
                        failure,
                        "admin",
                        "The key could not be removed.",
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
