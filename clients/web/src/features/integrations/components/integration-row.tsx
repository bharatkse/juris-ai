"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { SettingRow } from "@/components/ui/setting-row";
import { disconnect, startConnecting } from "@/features/integrations/api";
import type { IntegrationTexts } from "@/features/integrations/catalog";
import { ApiError } from "@/lib/api/errors";
import type { IntegrationStatus } from "@/types/api";

function errorText(error: unknown, texts: IntegrationTexts): string {
  if (error instanceof ApiError) {
    if (error.httpStatus === 403) return texts.notPermitted;
    if (error.code === "ALREADY_CONNECTED") return texts.alreadyConnected;
  }
  return texts.unavailable;
}

export function IntegrationRow({
  status: { integration, available, connection },
  texts,
  result,
  onChanged,
}: {
  status: IntegrationStatus;
  texts: IntegrationTexts;
  /** What came of the vendor's page. */
  result?: string;
  onChanged: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const starting = useMutation({
    mutationFn: () => startConnecting(integration),
    onSuccess: ({ url }) => window.location.assign(url),
  });
  const ending = useMutation({
    mutationFn: () => disconnect(integration),
    onSettled: () => {
      setConfirming(false);
      onChanged();
    },
  });
  const active = Boolean(connection?.active);
  const failed = ending.error ?? starting.error;
  const notRevoked = !failed && ending.data?.revoked === false;
  const returned =
    result === "connected"
      ? active
        ? texts.connected
        : null
      : result && Object.hasOwn(texts.results, result)
        ? texts.results[result]
        : null;
  const notice = failed
    ? errorText(failed, texts)
    : ending.data
      ? notRevoked
        ? texts.notRevoked
        : texts.disconnected
      : returned;

  return (
    <>
      {notice ? (
        <p
          role={failed ? "alert" : "status"}
          className="border-b border-border py-3 text-body leading-6"
        >
          {notice}
          {notRevoked ? (
            <>
              {" "}
              <a
                href={texts.vendorPage.url}
                target="_blank"
                rel="noreferrer"
                className="underline underline-offset-4"
              >
                {texts.vendorPage.label}
              </a>
            </>
          ) : null}
        </p>
      ) : null}
      <SettingRow
        label={texts.name}
        description={
          !available
            ? texts.notSetUp
            : active
              ? `Connected as ${connection?.address ?? "your account"}. ${texts.howItWorks}`
              : connection
                ? texts.ended
                : `Not connected. ${texts.howItWorks}`
        }
      >
        {active || (connection && !available) ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setConfirming(true)}
          >
            Disconnect
          </Button>
        ) : available ? (
          <Button
            type="button"
            variant="primary"
            size="sm"
            loading={starting.isPending || starting.isSuccess}
            onClick={() => starting.mutate()}
          >
            {connection ? "Connect again" : texts.connect}
          </Button>
        ) : null}
      </SettingRow>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Disconnect ${texts.name}?`}
        description={texts.disconnectConfirm}
        confirmLabel="Disconnect"
        loading={ending.isPending}
        onConfirm={() => ending.mutate()}
      />
    </>
  );
}
