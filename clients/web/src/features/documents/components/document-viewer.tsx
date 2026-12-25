"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { PAGES } from "@/config/pages";
import { useDocumentContent, useDocuments } from "@/features/documents/queries";
import { useDocumentTitle } from "@/lib/use-document-title";

export function DocumentViewer({ documentId }: { documentId: string }) {
  const documents = useDocuments();
  const content = useDocumentContent(documentId);
  const document = (documents.data ?? []).find(
    (item) => item.id === documentId,
  );
  const [url, setUrl] = useState<string | null>(null);
  useDocumentTitle(document?.name);

  useEffect(() => {
    const blob = content.data;
    if (!blob) {
      setUrl(null);
      return;
    }
    const next = URL.createObjectURL(blob);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [content.data]);

  return (
    <PageContainer>
      <Link
        href="/library"
        className="text-body text-muted-foreground hover:text-foreground"
      >
        {PAGES.library.title}
      </Link>
      {documents.isPending || content.isPending ? (
        <Skeleton className="mt-6 h-96" />
      ) : !document ? (
        <div className="mt-8">
          <h1 className="text-h1 font-semibold">Document not found</h1>
          <Button
            type="button"
            variant="ghost"
            className="mt-3"
            onClick={() => void documents.refetch()}
          >
            Retry
          </Button>
        </div>
      ) : (
        <>
          <PageHeader title={document.name} className="mt-3" />
          {url && document.mime === "application/pdf" ? (
            <iframe
              title={document.name}
              src={url}
              className="mt-6 h-[70dvh] w-full rounded-lg border border-border bg-surface"
            />
          ) : url && document.mime.startsWith("image/") ? (
            // The file bytes came from this user's library, not a remote URL.
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={url}
              alt={document.name}
              className="mt-6 max-h-[70dvh] rounded-lg border border-border object-contain"
            />
          ) : (
            <p className="mt-6 text-body text-muted-foreground">
              {content.data
                ? "This file type opens from the library card. A preview is not available."
                : "Download isn't available yet."}
            </p>
          )}
        </>
      )}
    </PageContainer>
  );
}
