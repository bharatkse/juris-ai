import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { PermissionsPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("permissions");

export default function Page() {
  if (isSettingsPageHidden("permissions")) notFound();
  return <PermissionsPage />;
}
