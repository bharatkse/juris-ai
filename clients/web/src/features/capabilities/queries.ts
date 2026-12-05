"use client";

import { useQuery } from "@tanstack/react-query";

import { getCapabilities, type ServerCapabilities } from "./api";

export const capabilitiesKeys = {
  all: ["capabilities"] as const,
};

/**
 * What this deployment can do for the signed-in user (GET /capabilities).
 * Components use it to hide RAG-dependent UI (citations, memory) and the
 * admin-only System settings page, instead of showing errors.
 */
export function useCapabilities() {
  return useQuery({
    queryKey: capabilitiesKeys.all,
    queryFn: ({ signal }) => getCapabilities(signal),
    staleTime: 30_000,
  });
}

/** RAG answers (citations, library answers) are available. */
export function ragAvailable(capabilities?: ServerCapabilities): boolean {
  // Until the response arrives, keep today's UI rather than flash it away.
  return capabilities === undefined || capabilities.rag === "enabled";
}
