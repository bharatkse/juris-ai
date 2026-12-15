"use client";

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import { capabilitiesKeys } from "@/features/capabilities/queries";
import { usageKeys } from "@/features/usage/queries";

import {
  deleteMyProviderKey,
  deleteMyRole,
  deleteProviderCredential,
  getCredentialKey,
  getLLMSettings,
  getMyLLMSettings,
  listMyProviderKeys,
  listProviderCredentials,
  listUserKeys,
  revokeUserKey,
  setMyRole,
  setProviderKey,
  testProviderKey,
  updateLLMRole,
  type CredentialKey,
  type KeyedProvider,
  type RoleName,
  type Scope,
  type SetProviderCredential,
  type UpdateLLMRole,
} from "./api";

export const modelsKeys = {
  all: ["models"] as const,
  defaults: () => [...modelsKeys.all, "defaults"] as const,
  globalKeys: () => [...modelsKeys.all, "global-keys"] as const,
  userKeys: (query: { offset: number; limit: number }) =>
    [...modelsKeys.all, "user-keys", query] as const,
  mine: () => [...modelsKeys.all, "me"] as const,
  myKeys: () => [...modelsKeys.all, "my-keys"] as const,
  credentialKey: (scope: Scope) =>
    [...modelsKeys.all, "credential-key", scope] as const,
};

/** The public transport key changes only when the server's is rotated. */
const CREDENTIAL_KEY_STALE_MS = 5 * 60_000;

/** Every models query, and what depends on them (answers' provider, own-key usage). */
function refreshAll(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: modelsKeys.all });
  void queryClient.invalidateQueries({ queryKey: capabilitiesKeys.all });
}

// -- the deployment's defaults (admin) ----------------------------------------

export function useLLMSettings(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.defaults(),
    queryFn: ({ signal }) => getLLMSettings(signal),
    enabled,
  });
}

export function useUpdateLLMRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { role: RoleName; body: UpdateLLMRole }) =>
      updateLLMRole(input.role, input.body),
    onSuccess: (settings) =>
      queryClient.setQueryData(modelsKeys.defaults(), settings),
    // A user's effective models follow the defaults; the answers' provider is a capability.
    onSettled: () => refreshAll(queryClient),
  });
}

export function useProviderCredentials(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.globalKeys(),
    queryFn: ({ signal }) => listProviderCredentials(signal),
    enabled,
  });
}

export function useDeleteProviderCredential() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { provider: KeyedProvider; version: number }) =>
      deleteProviderCredential(input.provider, input.version),
    onSettled: () => refreshAll(queryClient),
  });
}

export function useUserKeys(
  query: { offset: number; limit: number },
  enabled = true,
) {
  return useQuery({
    queryKey: modelsKeys.userKeys(query),
    queryFn: ({ signal }) => listUserKeys(query, signal),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useRevokeUserKey() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { userId: string; provider: KeyedProvider }) =>
      revokeUserKey(input.userId, input.provider),
    onSettled: () => refreshAll(queryClient),
  });
}

// -- a user's own (me) --------------------------------------------------------

export function useMyLLMSettings(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.mine(),
    queryFn: ({ signal }) => getMyLLMSettings(signal),
    enabled,
  });
}

export function useSetMyRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { role: RoleName; body: UpdateLLMRole }) =>
      setMyRole(input.role, input.body),
    onSuccess: (settings) =>
      queryClient.setQueryData(modelsKeys.mine(), settings),
    onSettled: () => refreshAll(queryClient),
  });
}

export function useDeleteMyRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { role: RoleName; version: number }) =>
      deleteMyRole(input.role, input.version),
    onSuccess: (settings) =>
      queryClient.setQueryData(modelsKeys.mine(), settings),
    onSettled: () => refreshAll(queryClient),
  });
}

export function useMyProviderKeys(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.myKeys(),
    queryFn: ({ signal }) => listMyProviderKeys(signal),
    enabled,
  });
}

export function useDeleteMyProviderKey() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { provider: KeyedProvider; version: number }) =>
      deleteMyProviderKey(input.provider, input.version),
    onSuccess: (settings) =>
      queryClient.setQueryData(modelsKeys.mine(), settings),
    onSettled: () => {
      refreshAll(queryClient);
      // Calls on the shared key count toward the allowance again.
      void queryClient.invalidateQueries({ queryKey: usageKeys.all });
    },
  });
}

// -- either scope -------------------------------------------------------------

/** Loads (or reuses) the public key a provider key is encrypted to. */
export function useCredentialKeyLoader(
  scope: Scope,
): () => Promise<CredentialKey> {
  const queryClient = useQueryClient();
  return () =>
    queryClient.fetchQuery({
      queryKey: modelsKeys.credentialKey(scope),
      queryFn: () => getCredentialKey(scope),
      staleTime: CREDENTIAL_KEY_STALE_MS,
    });
}

/**
 * Store a provider key. Its variables are the encrypted body only: the
 * plaintext never reaches the mutation cache.
 */
export function useSetProviderKey(scope: Scope) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      provider: KeyedProvider;
      body: SetProviderCredential;
    }) => setProviderKey(scope, input.provider, input.body),
    onError: () => {
      // A rotated transport key: fetch the current one next time.
      void queryClient.invalidateQueries({
        queryKey: modelsKeys.credentialKey(scope),
      });
    },
    onSettled: () => {
      refreshAll(queryClient);
      if (scope === "me")
        void queryClient.invalidateQueries({ queryKey: usageKeys.all });
    },
  });
}

export function useTestProviderKey(scope: Scope) {
  return useMutation({
    mutationFn: (provider: KeyedProvider) => testProviderKey(scope, provider),
  });
}
