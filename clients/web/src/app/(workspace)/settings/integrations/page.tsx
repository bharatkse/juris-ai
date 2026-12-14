import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { IntegrationsPage } from "@/features/settings/components/placeholder-pages";

export const metadata: Metadata = { title: "Integrations" };

export default function Page() {
  if (isSettingsPageHidden("integrations")) notFound();
  return <IntegrationsPage />;
}
