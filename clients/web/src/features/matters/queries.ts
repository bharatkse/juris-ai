"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useCurrentUser } from "@/features/auth/use-current-user";
import { getMatterRepository } from "@/features/matters/repository";
import type { Matter, MatterDraft } from "@/features/matters/types";

export const matterKeys = {
  all: ["matters"] as const,
  list: () => [...matterKeys.all, "list"] as const,
  detail: (id: string) => [...matterKeys.all, "detail", id] as const,
};

function useRepo() {
  const user = useCurrentUser();
  return {
    ready: Boolean(user.data?.id),
    repo: user.data?.id ? getMatterRepository(user.data.id) : null,
  };
}

export function useMatters() {
  const { ready, repo } = useRepo();
  return useQuery({
    queryKey: matterKeys.list(),
    queryFn: () => repo!.list(),
    enabled: ready && Boolean(repo),
  });
}

export function useMatter(id?: string) {
  const { ready, repo } = useRepo();
  return useQuery({
    queryKey: matterKeys.detail(id ?? ""),
    queryFn: () => repo!.get(id as string),
    enabled: ready && Boolean(id) && Boolean(repo),
  });
}

export function useCreateMatter() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: (draft: MatterDraft) => {
      if (!repo) throw new Error("Sign in to create a matter.");
      return repo.create(draft);
    },
    onSuccess: (matter: Matter) => {
      queryClient.setQueryData(matterKeys.detail(matter.id), matter);
      void queryClient.invalidateQueries({ queryKey: matterKeys.list() });
    },
  });
}

export function useUpdateMatter() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: ({
      id,
      draft,
    }: {
      id: string;
      draft: Partial<MatterDraft>;
    }) => {
      if (!repo) throw new Error("Sign in to update a matter.");
      return repo.update(id, draft);
    },
    onSuccess: (matter: Matter) => {
      queryClient.setQueryData(matterKeys.detail(matter.id), matter);
      void queryClient.invalidateQueries({ queryKey: matterKeys.list() });
    },
  });
}

export function useDeleteMatter() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: (id: string) => {
      if (!repo) throw new Error("Sign in to delete a matter.");
      return repo.delete(id);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: matterKeys.all });
    },
  });
}

export function useAttachMatterConversation() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: ({
      matterId,
      conversationId,
      remove = false,
    }: {
      matterId: string;
      conversationId: string;
      remove?: boolean;
    }) => {
      if (!repo) throw new Error("Sign in to update a matter.");
      return remove
        ? repo.removeConversation(matterId, conversationId)
        : repo.addConversation(matterId, conversationId);
    },
    onSuccess: (matter: Matter) => {
      queryClient.setQueryData(matterKeys.detail(matter.id), matter);
      void queryClient.invalidateQueries({ queryKey: matterKeys.list() });
    },
  });
}

export function useAttachMatterDocument() {
  const queryClient = useQueryClient();
  const { repo } = useRepo();
  return useMutation({
    mutationFn: ({
      matterId,
      documentId,
      remove = false,
    }: {
      matterId: string;
      documentId: string;
      remove?: boolean;
    }) => {
      if (!repo) throw new Error("Sign in to update a matter.");
      return remove
        ? repo.removeDocument(matterId, documentId)
        : repo.addDocument(matterId, documentId);
    },
    onSuccess: (matter: Matter) => {
      queryClient.setQueryData(matterKeys.detail(matter.id), matter);
      void queryClient.invalidateQueries({ queryKey: matterKeys.list() });
    },
  });
}

export function useMatterPersistence() {
  const { repo } = useRepo();
  return repo?.persistence ?? "local";
}
