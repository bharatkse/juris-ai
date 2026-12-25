import { LibraryPage } from "@/features/documents/components/library-page";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("library");

export default function LibraryRoutePage() {
  return <LibraryPage />;
}
