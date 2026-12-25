import { pageMetadata } from "@/config/pages";
import { DocumentViewer } from "@/features/documents/components/document-viewer";

export const metadata = pageMetadata("document");

export default async function LibraryDocumentPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <DocumentViewer documentId={id} />;
}
