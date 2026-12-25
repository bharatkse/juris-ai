import { DashboardPage } from "@/features/dashboard/components/dashboard-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("dashboard");

export default function Page() {
  return <DashboardPage />;
}
