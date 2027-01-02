"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { SettingRow, SettingsSection } from "@/components/ui/setting-row";
import { PAGES } from "@/config/pages";
import { COPY } from "@/constants/copy";
import {
  disconnectGmail,
  getGmailStatus,
  startGmail,
} from "@/features/integrations/api";
import { ApiError } from "@/lib/api/errors";

/** Where a user removes an app's access to their Google account. */
const GOOGLE_ACCESS_URL = "https://myaccount.google.com/connections";

/** What came of Google's page (app/api/connections/gmail/callback). */
const RESULT_COPY: Record<string, string> = {
  cancelled: COPY.gmailCancelled,
  sending_not_allowed: COPY.gmailSendingNotAllowed,
  expired: COPY.gmailExpired,
  refused: COPY.gmailRefused,
  unavailable: COPY.gmailUnavailable,
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.httpStatus === 403) return COPY.gmailNotPermitted;
    if (error.code === "ALREADY_CONNECTED") return COPY.gmailAlreadyConnected;
  }
  return COPY.gmailUnavailable;
}

export function IntegrationsPage({ result }: { result?: string }) {
  const [confirming, setConfirming] = useState(false);
  const status = useQuery({
    queryKey: ["connections", "gmail"],
    queryFn: ({ signal }) => getGmailStatus(signal),
    retry: false,
    // An address: gone with the page.
    gcTime: 0,
  });
  const start = useMutation({
    mutationFn: startGmail,
    onSuccess: ({ url }) => window.location.assign(url),
  });
  const disconnect = useMutation({
    mutationFn: disconnectGmail,
    onSettled: () => {
      setConfirming(false);
      void status.refetch();
    },
  });
  const connection = status.data?.connection;
  const active = Boolean(connection?.active);
  const failed = disconnect.error ?? start.error;
  const notice = failed
    ? errorText(failed)
    : disconnect.data
      ? disconnect.data.revoked
        ? COPY.gmailDisconnected
        : COPY.gmailNotRevoked
      : result === "connected"
        ? active
          ? COPY.gmailConnected
          : null
        : ((result && RESULT_COPY[result]) ?? null);

  return (
    <>
      <SettingsSection
        level={1}
        title={PAGES.integrations.title}
        description="Connect other tools to Juris AI."
      >
        {notice ? (
          <p
            role={failed ? "alert" : "status"}
            className="border-b border-border py-3 text-body leading-6"
          >
            {notice}
            {!failed && disconnect.data && !disconnect.data.revoked ? (
              <>
                {" "}
                <a
                  href={GOOGLE_ACCESS_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-4"
                >
                  Open your Google account
                </a>
              </>
            ) : null}
          </p>
        ) : null}
        {status.isPending ? (
          <p role="status" className="py-6 text-body text-muted-foreground">
            Loading…
          </p>
        ) : status.isError ? (
          <div className="flex flex-wrap items-center gap-3 py-6">
            <p role="alert" className="text-body">
              {errorText(status.error)}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              loading={status.isFetching}
              onClick={() => void status.refetch()}
            >
              Try again
            </Button>
          </div>
        ) : (
          <SettingRow
            label="Gmail"
            description={
              !status.data.available
                ? COPY.gmailNotSetUp
                : active
                  ? `Connected as ${connection?.address ?? "your account"}. ${COPY.gmailHowItSends}`
                  : connection
                    ? COPY.gmailEnded
                    : `Not connected. ${COPY.gmailHowItSends}`
            }
          >
            {active || (connection && !status.data.available) ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setConfirming(true)}
              >
                Disconnect
              </Button>
            ) : status.data.available ? (
              <Button
                type="button"
                variant="primary"
                size="sm"
                loading={start.isPending || start.isSuccess}
                onClick={() => start.mutate()}
              >
                {connection ? "Connect again" : "Connect Gmail"}
              </Button>
            ) : null}
          </SettingRow>
        )}
      </SettingsSection>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title="Disconnect Gmail?"
        description={COPY.gmailDisconnectConfirm}
        confirmLabel="Disconnect"
        loading={disconnect.isPending}
        onConfirm={() => disconnect.mutate()}
      />
    </>
  );
}
