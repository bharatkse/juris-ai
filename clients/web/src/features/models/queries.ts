"use client";

import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import { capabilitiesKeys } from "@/features/capabilities/queries";

import {
  getDefaults,
  getKeyEncryption,
  getMySettings,
  listProviders,
  recheckModel,
  removeProviderKey,
  setDefault,
  setProviderKey,
  setRole,
  syncProvider,
  testProviderKey,
  type KeyEncryption,
  type Provider,
  type ProviderName,
  type RoleName,
  type SetProviderKey,
} from "./api";

export const modelsKeys = {
  all: ["models"] as const,
  providers: () => [...modelsKeys.all, "providers"] as const,
  defaults: () => [...modelsKeys.all, "defaults"] as const,
  mine: () => [...modelsKeys.all, "me"] as const,
  keyEncryption: () => [...modelsKeys.all, "key-encryption"] as const,
};

/** The transport key changes only when the app secret does. */
const KEY_ENCRYPTION_STALE_MS = 5 * 60_000;

/** While models are being checked (in the background), poll for the outcome. */
export const CHECKING_POLL_MS = 5_000;

export function checking(providers: readonly Provider[] | undefined): boolean {
  return (
    providers?.some((provider) =>
      provider.models.some((model) => model.status === "needs_check"),
    ) ?? false
  );
}

export function useProviders(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.providers(),
    queryFn: ({ signal }) => listProviders(signal),
    enabled,
    refetchInterval: (query) =>
      checking(query.state.data) ? CHECKING_POLL_MS : false,
  });
}

export function useDefaults(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.defaults(),
    queryFn: ({ signal }) => getDefaults(signal),
    enabled,
  });
}

export function useMySettings(enabled = true) {
  return useQuery({
    queryKey: modelsKeys.mine(),
    queryFn: ({ signal }) => getMySettings(signal),
    enabled,
  });
}

/** A provider's models changed: every view built from them is stale. */
function refreshModels(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: modelsKeys.all });
}

/** Put the returned provider in the list, then reload what depends on it. */
function providerChanged(queryClient: QueryClient, provider: Provider) {
  queryClient.setQueryData<Provider[]>(modelsKeys.providers(), (list) =>
    list?.map((item) =>
      item.provider === provider.provider ? provider : item,
    ),
  );
  void queryClient.invalidateQueries({ queryKey: modelsKeys.defaults() });
  void queryClient.invalidateQueries({ queryKey: modelsKeys.mine() });
}

export function useSyncProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (provider: ProviderName) => syncProvider(provider),
    onSuccess: (provider) => providerChanged(queryClient, provider),
  });
}

export function useRecheckModel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (modelId: string) => recheckModel(modelId),
    onSuccess: (provider) => providerChanged(queryClient, provider),
  });
}

export function useSetDefault() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      role: RoleName;
      provider: ProviderName;
      model: string;
    }) =>
      setDefault(input.role, { provider: input.provider, model: input.model }),
    onSuccess: (defaults) => {
      queryClient.setQueryData(modelsKeys.defaults(), defaults);
      void queryClient.invalidateQueries({ queryKey: modelsKeys.mine() });
      void queryClient.invalidateQueries({ queryKey: capabilitiesKeys.all });
    },
  });
}

export function useSetRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { role: RoleName; modelId: string | null }) =>
      setRole(input.role, input.modelId),
    onSuccess: (settings) =>
      queryClient.setQueryData(modelsKeys.mine(), settings),
  });
}

/** A key change makes the provider's models usable or not: reload them all. */
function refreshAfterKeyChange(queryClient: QueryClient) {
  refreshModels(queryClient);
  void queryClient.invalidateQueries({ queryKey: capabilitiesKeys.all });
}

/** Loads (or reuses) the public key a provider key is encrypted to. */
export function useKeyEncryptionLoader(): () => Promise<KeyEncryption> {
  const queryClient = useQueryClient();
  return () =>
    queryClient.fetchQuery({
      queryKey: modelsKeys.keyEncryption(),
      queryFn: getKeyEncryption,
      staleTime: KEY_ENCRYPTION_STALE_MS,
    });
}

/**
 * Store a provider key. Its variables are the encrypted body only: the
 * plaintext never reaches the mutation cache.
 */
export function useSetProviderKey() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { provider: ProviderName; body: SetProviderKey }) =>
      setProviderKey(input.provider, input.body),
    onError: () => {
      // A changed app secret: fetch the current transport key next time.
      void queryClient.invalidateQueries({
        queryKey: modelsKeys.keyEncryption(),
      });
    },
    onSettled: () => refreshAfterKeyChange(queryClient),
  });
}

export function useRemoveProviderKey() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (provider: ProviderName) => removeProviderKey(provider),
    onSettled: () => refreshAfterKeyChange(queryClient),
  });
}

export function useTestProviderKey() {
  return useMutation({
    mutationFn: (provider: ProviderName) => testProviderKey(provider),
  });
}
