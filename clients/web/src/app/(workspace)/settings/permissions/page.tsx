import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { PermissionsPage } from "@/features/settings/components/placeholder-pages";

export const metadata: Metadata = { title: "Permissions" };

export default function Page() {
  if (isSettingsPageHidden("permissions")) notFound();
  return <PermissionsPage />;
}
