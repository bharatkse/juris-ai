import { AdminPage } from "@/features/settings/components/placeholder-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("admin");

export default function Page() {
  return <AdminPage />;
}
