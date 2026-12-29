import { AppearancePage } from "@/features/settings/components/appearance-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("appearance");

export default function Page() {
  return <AppearancePage />;
}
