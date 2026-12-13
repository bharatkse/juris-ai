import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { NotificationsPage } from "@/features/settings/components/placeholder-pages";

export const metadata: Metadata = { title: "Notifications" };

export default function Page() {
  if (isSettingsPageHidden("notifications")) notFound();
  return <NotificationsPage />;
}
