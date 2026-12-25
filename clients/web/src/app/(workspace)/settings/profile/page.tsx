import { ProfilePage } from "@/features/settings/components/profile-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("profile");

export default function Page() {
  return <ProfilePage />;
}
