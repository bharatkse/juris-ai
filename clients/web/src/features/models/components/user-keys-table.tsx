"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";

import type { UserProviderKeyItem } from "../api";
import { errorMessage, PROVIDER_LABEL } from "../labels";
import { useRevokeUserKey, useUserKeys } from "../queries";

const PAGE_SIZE = 20;
const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/** Users' own keys: whose, which provider, the last 4. Never the key. */
export function UserKeysTable() {
  const [offset, setOffset] = useState(0);
  const keys = useUserKeys({ offset, limit: PAGE_SIZE });
  const revoke = useRevokeUserKey();
  const [pending, setPending] = useState<UserProviderKeyItem | null>(null);
  const [error, setError] = useState<string | null>(null);
  const page = keys.data;

  return (
    <div className="space-y-3 py-4">
      {keys.isError ? (
        <p role="alert" className="text-body text-danger">
          Users&apos; keys could not be loaded.
        </p>
      ) : keys.isPending ? (
        <p className="text-body text-muted-foreground">Loading…</p>
      ) : page && page.items.length === 0 ? (
        <p className="text-body text-muted-foreground">
          No user has added a key.
        </p>
      ) : page ? (
        <div>
          <div
            className="relative overflow-x-auto"
            role="region"
            aria-label="Users' API keys"
            tabIndex={0}
          >
            <table className="w-full text-left text-body">
              <caption className="sr-only">API keys users have added</caption>
              <thead className="text-caption text-muted-foreground">
                <tr>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    User
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Provider
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Key
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Added
                  </th>
                  <th scope="col" className="py-2 font-medium">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((row) => (
                  <tr
                    key={`${row.user_id}-${row.provider}`}
                    className="border-t border-border"
                  >
                    <td className="py-2 pr-4">
                      <span className="block">{row.email ?? row.user_id}</span>
                      {row.email ? (
                        <span className="block font-mono text-caption text-muted-foreground">
                          {row.user_id}
                        </span>
                      ) : null}
                    </td>
                    <td className="py-2 pr-4">
                      {PROVIDER_LABEL[row.provider]}
                    </td>
                    <td className="py-2 pr-4 font-mono">
                      …{row.api_key_fingerprint}
                    </td>
                    <td className="py-2 pr-4">
                      {DATE.format(new Date(row.updated_at))}
                    </td>
                    <td className="py-2 text-right">
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={`Revoke ${row.email ?? row.user_id}'s ${PROVIDER_LABEL[row.provider]} key`}
                        loading={
                          revoke.isPending &&
                          revoke.variables?.userId === row.user_id &&
                          revoke.variables.provider === row.provider
                        }
                        onClick={() => setPending(row)}
                      >
                        Revoke
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between gap-3 pt-3 text-caption text-muted-foreground">
            <span>
              {page.pagination.offset + 1}–
              {page.pagination.offset + page.items.length} of{" "}
              {page.pagination.total}
            </span>
            <div className="flex gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={offset === 0}
                onClick={() =>
                  setOffset((value) => Math.max(0, value - PAGE_SIZE))
                }
              >
                Previous
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!page.pagination.has_more}
                onClick={() => setOffset((value) => value + PAGE_SIZE)}
              >
                Next
              </Button>
            </div>
          </div>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="text-body text-danger">
          {error}
        </p>
      ) : null}
      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null);
        }}
        title={
          pending
            ? `Revoke ${pending.email ?? pending.user_id}'s ${PROVIDER_LABEL[pending.provider]} key?`
            : "Revoke this key?"
        }
        description="The key is deleted. From their next question they use the shared key, and that use counts toward their allowance. They can add a key again."
        confirmLabel="Revoke"
        onConfirm={() => {
          const row = pending;
          setPending(null);
          if (!row) return;
          setError(null);
          revoke.mutate(
            { userId: row.user_id, provider: row.provider },
            {
              onSuccess: () => {
                toast.success("Key revoked.");
                // The last row of a page: step back.
                if (page && page.items.length === 1 && offset > 0) {
                  setOffset((value) => Math.max(0, value - PAGE_SIZE));
                }
              },
              onError: (failure) =>
                setError(
                  errorMessage(
                    failure,
                    "admin",
                    "The key could not be revoked.",
                  ),
                ),
            },
          );
        }}
      />
    </div>
  );
}
