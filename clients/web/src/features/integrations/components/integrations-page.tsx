"use client";

import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { SettingsSection } from "@/components/ui/setting-row";
import { PAGES } from "@/config/pages";
import { COPY } from "@/constants/copy";
import { getIntegrations } from "@/features/integrations/api";
import { INTEGRATIONS } from "@/features/integrations/catalog";
import { IntegrationRow } from "@/features/integrations/components/integration-row";
import { ApiError } from "@/lib/api/errors";

/** `returned`: the integration whose sign-in just ended, and how. */
export function IntegrationsPage({
  returned,
}: {
  returned?: { integration: string; result: string };
}) {
  const query = useQuery({
    queryKey: ["connections"],
    queryFn: ({ signal }) => getIntegrations(signal),
    retry: false,
    // Addresses: gone with the page.
    gcTime: 0,
  });
  const shown = (query.data?.integrations ?? []).flatMap((status) => {
    const texts = Object.hasOwn(INTEGRATIONS, status.integration)
      ? INTEGRATIONS[status.integration]
      : undefined;
    return texts ? [{ status, texts }] : [];
  });

  return (
    <SettingsSection
      level={1}
      title={PAGES.integrations.title}
      description="Connect other tools to Juris AI."
    >
      {query.isPending ? (
        <p role="status" className="py-6 text-body text-muted-foreground">
          Loading…
        </p>
      ) : query.isError ? (
        <div className="flex flex-wrap items-center gap-3 py-6">
          <p role="alert" className="text-body">
            {query.error instanceof ApiError && query.error.httpStatus === 403
              ? COPY.integrationsNotPermitted
              : COPY.integrationsUnavailable}
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            loading={query.isFetching}
            onClick={() => void query.refetch()}
          >
            Try again
          </Button>
        </div>
      ) : shown.length === 0 ? (
        <p className="py-6 text-body text-muted-foreground">
          {COPY.integrationsNone}
        </p>
      ) : (
        shown.map(({ status, texts }) => (
          <IntegrationRow
            key={status.integration}
            status={status}
            texts={texts}
            result={
              returned?.integration === status.integration
                ? returned.result
                : undefined
            }
            onChanged={() => void query.refetch()}
          />
        ))
      )}
    </SettingsSection>
  );
}
