import type { Metadata } from "next";

import { SystemSettingsPage } from "@/features/system-settings/components/system-settings-page";

export const metadata: Metadata = { title: "System" };

export default function Page() {
  return <SystemSettingsPage />;
}
