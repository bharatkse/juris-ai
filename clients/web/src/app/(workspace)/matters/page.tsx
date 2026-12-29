import { MattersIndex } from "@/features/matters/components/matters-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("matters");

export default function Page() {
  return <MattersIndex />;
}
