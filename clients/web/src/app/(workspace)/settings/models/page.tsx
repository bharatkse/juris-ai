import { ModelsPage } from "@/features/models/components/models-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("models");

export default function Page() {
  return <ModelsPage />;
}
