import { PrivacyPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("privacy");

export default function Page() {
  return <PrivacyPage />;
}
