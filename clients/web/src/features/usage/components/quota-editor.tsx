"use client";

import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import {
  draftKey,
  fromDraft,
  MEMBER_ROLE,
  toDraft,
  type QuotaDraft,
  type RoleLimitDraft,
  type UserOverrideDraft,
} from "@/features/usage/quota-draft";
import {
  useQuotaSettings,
  useUpdateQuotaSettings,
} from "@/features/usage/queries";
import type { QuotaWindow } from "@/features/usage/types";
import { ApiError } from "@/lib/api/errors";
import { useUnsavedChange } from "@/features/settings/unsaved-changes";

function saveError(error: unknown): string {
  if (error instanceof ApiError) {
    if (
      error.httpStatus === 409 &&
      error.code === "SETTINGS_VERSION_CONFLICT"
    ) {
      return "Someone changed these limits since you loaded them. Reload to see the current limits.";
    }
    const fields = Object.values(error.fields ?? {}).flat();
    return fields.length
      ? `${error.message} ${fields.join(" ")}`
      : error.message;
  }
  return "The limits could not be saved.";
}

function TrashButton({
  label,
  onClick,
  disabled,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-xs"
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
    >
      <Trash2
        className={ICON_SIZES.chip}
        strokeWidth={ICON_STROKE}
        aria-hidden="true"
      />
    </Button>
  );
}

export function QuotaEditor() {
  const settings = useQuotaSettings();
  const update = useUpdateQuotaSettings();
  const [draft, setDraft] = useState<QuotaDraft | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Edited since the limits last loaded or saved: switching tabs asks first.
  const [touched, setTouched] = useState(false);
  useUnsavedChange(touched);

  useEffect(() => {
    if (settings.data) {
      setDraft(toDraft(settings.data));
      setTouched(false);
    }
  }, [settings.data]);

  function edit(next: Parameters<typeof setDraft>[0]) {
    setTouched(true);
    setDraft(next);
  }

  if (settings.isPending) {
    return <p className="py-4 text-body text-muted-foreground">Loading…</p>;
  }
  if (settings.isError || draft === null) {
    return (
      <p role="alert" className="py-4 text-body text-danger">
        The limits could not be loaded.
      </p>
    );
  }
  const current = settings.data;
  const locked = current.locked;
  const disabled = locked || update.isPending;

  function setLimit(key: string, patch: Partial<RoleLimitDraft>) {
    edit(
      (value) =>
        value && {
          ...value,
          limits: value.limits.map((row) =>
            row.key === key ? { ...row, ...patch } : row,
          ),
        },
    );
  }
  function setOverride(key: string, patch: Partial<UserOverrideDraft>) {
    edit(
      (value) =>
        value && {
          ...value,
          overrides: value.overrides.map((row) =>
            row.key === key ? { ...row, ...patch } : row,
          ),
        },
    );
  }

  function save() {
    if (draft === null) return;
    const body = fromDraft(draft, current);
    if (!body.ok) {
      setError(body.error);
      return;
    }
    setError(null);
    update.mutate(body.value, {
      onSuccess: () => toast.success("Usage limits saved."),
      onError: (failure) => setError(saveError(failure)),
    });
  }

  return (
    <div className="space-y-6 py-4">
      {locked ? (
        <p className="text-body text-muted-foreground">
          These limits are pinned by the server&apos;s configuration and
          can&apos;t be changed here.
        </p>
      ) : null}
      <p className="text-body text-muted-foreground">
        Limits are in tokens. Leave a field empty for no limit.
      </p>

      <fieldset className="space-y-2" disabled={disabled}>
        <legend className="text-body font-medium text-foreground">
          By role
        </legend>
        <table className="w-full text-left text-body">
          <thead className="text-caption text-muted-foreground">
            <tr>
              <th scope="col" className="py-1 pr-2 font-medium">
                Role
              </th>
              <th scope="col" className="py-1 pr-2 font-medium">
                Daily
              </th>
              <th scope="col" className="py-1 pr-2 font-medium">
                Weekly
              </th>
              <th scope="col" className="w-8 py-1">
                <span className="sr-only">Remove</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {draft.limits.map((row) => (
              <tr key={row.key}>
                <td className="py-1 pr-2">
                  <Input
                    aria-label="Role"
                    value={row.role}
                    readOnly={row.role === MEMBER_ROLE}
                    onChange={(event) =>
                      setLimit(row.key, { role: event.target.value })
                    }
                  />
                </td>
                <td className="py-1 pr-2">
                  <Input
                    aria-label={`${row.role || "Role"} daily limit`}
                    inputMode="numeric"
                    placeholder="No limit"
                    value={row.daily}
                    onChange={(event) =>
                      setLimit(row.key, { daily: event.target.value })
                    }
                  />
                </td>
                <td className="py-1 pr-2">
                  <Input
                    aria-label={`${row.role || "Role"} weekly limit`}
                    inputMode="numeric"
                    placeholder="No limit"
                    value={row.weekly}
                    onChange={(event) =>
                      setLimit(row.key, { weekly: event.target.value })
                    }
                  />
                </td>
                <td className="py-1">
                  {row.role === MEMBER_ROLE ? null : (
                    <TrashButton
                      label={`Remove ${row.role || "role"} limits`}
                      onClick={() =>
                        edit(
                          (value) =>
                            value && {
                              ...value,
                              limits: value.limits.filter(
                                (item) => item.key !== row.key,
                              ),
                            },
                        )
                      }
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            edit(
              (value) =>
                value && {
                  ...value,
                  limits: [
                    ...value.limits,
                    { key: draftKey(), role: "", daily: "", weekly: "" },
                  ],
                },
            )
          }
        >
          <Plus
            className={ICON_SIZES.chip}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          Add role
        </Button>
      </fieldset>

      {/* Collapsed by default: the list grows with every user given a
          limit, and the Limits tab has to fit the screen. */}
      <details data-user-limits="">
        <summary className="cursor-pointer rounded-md text-body font-medium text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {`For one user (${draft.overrides.length})`}
        </summary>
        <fieldset className="mt-2 space-y-2" disabled={disabled}>
          <legend className="sr-only">For one user</legend>
          <p className="text-caption text-muted-foreground">
            Replaces the user&apos;s role limit for that window.
          </p>
          {draft.overrides.length ? (
            <table className="w-full text-left text-body">
              <thead className="text-caption text-muted-foreground">
                <tr>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    User ID
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    Window
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    Limit
                  </th>
                  <th scope="col" className="w-8 py-1">
                    <span className="sr-only">Remove</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {draft.overrides.map((row) => (
                  <tr key={row.key}>
                    <td className="py-1 pr-2">
                      <Input
                        aria-label="User ID"
                        value={row.userId}
                        onChange={(event) =>
                          setOverride(row.key, { userId: event.target.value })
                        }
                      />
                    </td>
                    <td className="py-1 pr-2">
                      <Select
                        aria-label="Window"
                        value={row.window}
                        onChange={(event) =>
                          setOverride(row.key, {
                            window: event.target.value as QuotaWindow,
                          })
                        }
                      >
                        <option value="daily">Daily</option>
                        <option value="weekly">Weekly</option>
                      </Select>
                    </td>
                    <td className="py-1 pr-2">
                      <Input
                        aria-label="User limit"
                        inputMode="numeric"
                        placeholder="No limit"
                        value={row.limit}
                        onChange={(event) =>
                          setOverride(row.key, { limit: event.target.value })
                        }
                      />
                    </td>
                    <td className="py-1">
                      <TrashButton
                        label="Remove user limit"
                        onClick={() =>
                          edit(
                            (value) =>
                              value && {
                                ...value,
                                overrides: value.overrides.filter(
                                  (item) => item.key !== row.key,
                                ),
                              },
                          )
                        }
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              edit(
                (value) =>
                  value && {
                    ...value,
                    overrides: [
                      ...value.overrides,
                      {
                        key: draftKey(),
                        userId: "",
                        window: "daily",
                        limit: "",
                      },
                    ],
                  },
              )
            }
          >
            <Plus
              className={ICON_SIZES.chip}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            Add user limit
          </Button>
        </fieldset>
      </details>

      {error ? (
        <p role="alert" className="text-body text-danger">
          {error}
        </p>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={update.isPending}
          onClick={() => {
            setError(null);
            void settings.refetch().then((result) => {
              if (result.data) setDraft(toDraft(result.data));
              setTouched(false);
            });
          }}
        >
          Reload
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={locked}
          loading={update.isPending}
          onClick={save}
        >
          Save limits
        </Button>
      </div>
    </div>
  );
}
