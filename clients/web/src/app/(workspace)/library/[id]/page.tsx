"use client";

import { useParams } from "next/navigation";

import { DocumentViewer } from "@/features/documents/components/document-viewer";

export default function LibraryDocumentPage() {
  const params = useParams<{ id: string }>();
  return <DocumentViewer documentId={params.id} />;
}
