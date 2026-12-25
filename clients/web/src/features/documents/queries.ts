"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useCurrentUser } from "@/features/auth/use-current-user";
import { getDocumentRepository } from "@/features/documents/repository";

export const documentKeys = {
  all: ["documents"] as const,
  list: () => [...documentKeys.all, "list"] as const,
};

function useRepo() {
  const user = useCurrentUser();
  return {
    ready: Boolean(user.data?.id),
    repo: user.data?.id ? getDocumentRepository(user.data.id) : null,
  };
}

export function useDocuments() {
  const { ready, repo } = useRepo();
  return useQuery({
    queryKey: documentKeys.list(),
    queryFn: () => repo!.list(),
    enabled: ready && Boolean(repo),
  });
}

export function useAddDocument() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: (meta: {
      name: string;
      mime: string;
      size: number;
      file?: Blob;
    }) => {
      if (!repo) throw new Error("Sign in to add a document.");
      return repo.add(meta);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: documentKeys.list() });
    },
  });
}

export function useRenameDocument() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => {
      if (!repo) throw new Error("Sign in to rename a document.");
      return repo.rename(id, name);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: documentKeys.list() });
    },
  });
}

export function useDocumentContent(id: string) {
  const { ready, repo } = useRepo();
  return useQuery({
    queryKey: [...documentKeys.all, "content", id] as const,
    queryFn: () => repo!.content(id),
    enabled: ready && Boolean(repo) && Boolean(id),
  });
}

/** Fetches a document's bytes (cached with the viewer's) and saves them. */
export function useDownloadDocument() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return async (document: { id: string; name: string }): Promise<boolean> => {
    if (!repo) return false;
    const blob = await queryClient.fetchQuery({
      queryKey: [...documentKeys.all, "content", document.id] as const,
      queryFn: () => repo.content(document.id),
    });
    if (!blob) return false;
    const url = URL.createObjectURL(blob);
    const link = window.document.createElement("a");
    link.href = url;
    link.download = document.name;
    link.click();
    URL.revokeObjectURL(url);
    return true;
  };
}

export function useRemoveDocument() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: (id: string) => {
      if (!repo) throw new Error("Sign in to remove a document.");
      return repo.remove(id);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: documentKeys.list() });
    },
  });
}

export function useDocumentPersistence() {
  const { repo } = useRepo();
  return repo?.persistence ?? "local";
}
