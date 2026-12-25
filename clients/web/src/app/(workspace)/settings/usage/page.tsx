import { UsagePage } from "@/features/usage/components/usage-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("usage");

export default function Page() {
  return <UsagePage />;
}
