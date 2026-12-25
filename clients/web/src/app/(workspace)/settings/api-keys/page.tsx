import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { ApiKeysPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("apiKeys");

export default function Page() {
  if (isSettingsPageHidden("api-keys")) notFound();
  return <ApiKeysPage />;
}
