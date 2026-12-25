import { ChambersPage } from "@/features/chambers/components/chambers-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("chambers");

export default function Page() {
  return <ChambersPage />;
}
