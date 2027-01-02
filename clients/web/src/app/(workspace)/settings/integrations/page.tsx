import { IntegrationsPage } from "@/features/integrations/components/integrations-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("integrations");

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { integration, result } = await searchParams;
  return (
    <IntegrationsPage
      returned={
        typeof integration === "string" && typeof result === "string"
          ? { integration, result }
          : undefined
      }
    />
  );
}
