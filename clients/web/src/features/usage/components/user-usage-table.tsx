"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { formatTokens, percentUsed } from "@/features/usage/format";
import { useResetUserUsage, useUserUsage } from "@/features/usage/queries";
import type { QuotaWindow, UserTokenTotal } from "@/features/usage/types";

const PAGE_SIZE = 20;

const WINDOW_NAME: Record<QuotaWindow, string> = {
  daily: "today",
  weekly: "this week",
};

export function UserUsageTable() {
  const [quotaWindow, setQuotaWindow] = useState<QuotaWindow>("daily");
  const [date, setDate] = useState("");
  const [offset, setOffset] = useState(0);
  const usage = useUserUsage({
    window: quotaWindow,
    ...(date ? { date } : {}),
    offset,
    limit: PAGE_SIZE,
  });
  const page = usage.data;
  const reset = useResetUserUsage();
  const [confirming, setConfirming] = useState<UserTokenTotal | null>(null);
  // A reset zeroes the current window only, so it's offered there only.
  const current = date === "";

  const resetUsage = (row: UserTokenTotal) => {
    const who = row.email ?? row.user_id;
    reset.mutate(
      { userId: row.user_id, window: quotaWindow },
      {
        onSuccess: () =>
          toast.success(
            `Usage for ${WINDOW_NAME[quotaWindow]} reset for ${who}.`,
          ),
        onError: () => toast.error(`Usage for ${who} could not be reset.`),
        onSettled: () => setConfirming(null),
      },
    );
  };

  return (
    <div className="space-y-3 py-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-caption text-muted-foreground">
          Window
          <Select
            size="sm"
            value={quotaWindow}
            onChange={(event) => {
              setQuotaWindow(event.target.value as QuotaWindow);
              setOffset(0);
            }}
          >
            <option value="daily">Day</option>
            <option value="weekly">Week</option>
          </Select>
        </label>
        <label className="flex flex-col gap-1 text-caption text-muted-foreground">
          Including the date
          <Input
            type="date"
            className="h-9"
            value={date}
            onChange={(event) => {
              setDate(event.target.value);
              setOffset(0);
            }}
          />
        </label>
      </div>

      {usage.isError ? (
        <p role="alert" className="text-body text-danger">
          Usage by user could not be loaded.
        </p>
      ) : usage.isPending ? (
        <p className="text-body text-muted-foreground">Loading…</p>
      ) : page && page.items.length === 0 ? (
        <p className="text-body text-muted-foreground">
          No usage in this window.
        </p>
      ) : page ? (
        <div>
          <div
            className="relative max-h-96 overflow-auto"
            data-scroll-table=""
            role="region"
            aria-label="Usage by user"
            tabIndex={0}
          >
            <table className="w-full text-left text-body">
              <caption className="sr-only">Tokens used per user</caption>
              <thead className="text-caption text-muted-foreground">
                <tr>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    User
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Role
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Used
                  </th>
                  <th scope="col" className="py-2 pr-4 font-medium">
                    Limit
                  </th>
                  {current ? (
                    <th scope="col" className="py-2 font-medium">
                      <span className="sr-only">Actions</span>
                    </th>
                  ) : null}
                </tr>
              </thead>
              <tbody>
                {page.items.map((row) => {
                  const percent = percentUsed(row.tokens_used, row.limit);
                  return (
                    <tr
                      key={`${row.user_id}-${row.window_start}`}
                      className="border-t border-border"
                    >
                      <td className="py-2 pr-4">
                        <span className="block">
                          {row.email ?? row.user_id}
                        </span>
                        {row.email ? (
                          <span className="block font-mono text-caption text-muted-foreground">
                            {row.user_id}
                          </span>
                        ) : null}
                      </td>
                      <td className="py-2 pr-4">{row.role ?? "—"}</td>
                      <td className="py-2 pr-4">
                        {formatTokens(row.tokens_used)}
                        {percent !== null ? (
                          <span className="text-muted-foreground">
                            {" "}
                            ({percent}%)
                          </span>
                        ) : null}
                      </td>
                      <td className="py-2 pr-4">
                        {row.limit === null || row.limit === undefined
                          ? "No limit"
                          : formatTokens(row.limit)}
                      </td>
                      {current ? (
                        <td className="py-2 text-right">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={
                              reset.isPending &&
                              reset.variables?.userId === row.user_id
                            }
                            aria-label={`Reset usage for ${row.email ?? row.user_id}`}
                            onClick={() => setConfirming(row)}
                          >
                            Reset usage
                          </Button>
                        </td>
                      ) : null}
                    </tr>
                  );
                })}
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
      <ConfirmDialog
        open={confirming !== null}
        onOpenChange={(open) => {
          if (!open) setConfirming(null);
        }}
        title={`Reset usage for ${confirming?.email ?? confirming?.user_id ?? ""}?`}
        description={`Their counted tokens for ${WINDOW_NAME[quotaWindow]} go back to 0, so they can ask questions again if the limit stopped them. Their usage history is kept.`}
        confirmLabel="Reset usage"
        loading={reset.isPending}
        onConfirm={() => {
          if (confirming) resetUsage(confirming);
        }}
      />
    </div>
  );
}
