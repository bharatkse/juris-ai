"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDocumentContent, useDocuments } from "@/features/documents/queries";

export function DocumentViewer({ documentId }: { documentId: string }) {
  const documents = useDocuments();
  const content = useDocumentContent(documentId);
  const document = (documents.data ?? []).find(
    (item) => item.id === documentId,
  );
  const [url, setUrl] = useState<string | null>(null);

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
    <div className="mx-auto h-full w-full max-w-6xl overflow-y-auto px-4 py-8 sm:px-8">
      <Link
        href="/library"
        className="text-sm text-muted-foreground hover:text-foreground"
      >
        Library
      </Link>
      {documents.isPending || content.isPending ? (
        <Skeleton className="mt-6 h-96" />
      ) : !document ? (
        <div className="mt-8">
          <h1 className="text-xl font-semibold">Document not found</h1>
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
          <h1 className="mt-3 text-2xl font-semibold tracking-[-0.02em]">
            {document.name}
          </h1>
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
            <p className="mt-6 text-sm text-muted-foreground">
              {content.data
                ? "This file type opens from the library card. A preview is not available."
                : "The file bytes are not on this device. A download endpoint is not available yet."}
            </p>
          )}
        </>
      )}
    </div>
  );
}
