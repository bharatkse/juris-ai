import { IntegrationsPage } from "@/features/integrations/components/integrations-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("integrations");

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<{ gmail?: string | string[] }>;
}) {
  const { gmail } = await searchParams;
  return (
    <IntegrationsPage result={typeof gmail === "string" ? gmail : undefined} />
  );
}
