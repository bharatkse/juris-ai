import { HelpPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("help");

export default function Page() {
  return <HelpPage />;
}
