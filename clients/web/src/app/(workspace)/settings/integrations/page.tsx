import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { IntegrationsPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("integrations");

export default function Page() {
  if (isSettingsPageHidden("integrations")) notFound();
  return <IntegrationsPage />;
}
