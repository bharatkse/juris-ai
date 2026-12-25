"use client";

import { useEffect } from "react";

import { documentTitle } from "@/config/pages";

/**
 * The document title for a page whose name comes with its data (a
 * conversation, a matter, a document). Static pages use `pageMetadata`.
 */
export function useDocumentTitle(title: string | undefined): void {
  useEffect(() => {
    if (title) document.title = documentTitle(title);
  }, [title]);
}
