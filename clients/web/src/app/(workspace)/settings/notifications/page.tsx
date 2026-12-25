import { notFound } from "next/navigation";

import { isSettingsPageHidden } from "@/config/navigation";
import { NotificationsPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("notifications");

export default function Page() {
  if (isSettingsPageHidden("notifications")) notFound();
  return <NotificationsPage />;
}
