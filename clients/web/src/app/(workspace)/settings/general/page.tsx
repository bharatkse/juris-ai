import { GeneralPage } from "@/features/settings/components/general-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("general");

export default function Page() {
  return <GeneralPage />;
}
