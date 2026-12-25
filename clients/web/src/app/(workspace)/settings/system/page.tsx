import { SystemSettingsPage } from "@/features/system-settings/components/system-settings-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("system");

export default function Page() {
  return <SystemSettingsPage />;
}
