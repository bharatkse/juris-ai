import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { ApiKeysPage } from "@/features/settings/components/placeholder-pages";

export const metadata: Metadata = { title: "API keys" };

export default function Page() {
  if (isSettingsPageHidden("api-keys")) notFound();
  return <ApiKeysPage />;
}
