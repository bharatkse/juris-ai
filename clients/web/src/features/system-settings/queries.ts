"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { capabilitiesKeys } from "@/features/capabilities/queries";
import { modelsKeys } from "@/features/models/queries";

import {
  listSystemSettings,
  resetSystemSetting,
  testLocalLLM,
  updateSystemSetting,
  type SystemSettingInput,
} from "./api";

export const systemSettingsKeys = {
  all: ["system-settings"] as const,
};

export function useSystemSettings(enabled = true) {
  return useQuery({
    queryKey: systemSettingsKeys.all,
    queryFn: ({ signal }) => listSystemSettings(signal),
    enabled,
  });
}

function useRefreshAfterWrite() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: systemSettingsKeys.all });
    // RAG or routing may have changed what the rest of the app can show.
    void queryClient.invalidateQueries({ queryKey: capabilitiesKeys.all });
    // Users' model settings follow llm.user_* (what they may choose).
    void queryClient.invalidateQueries({ queryKey: modelsKeys.all });
  };
}

export function useUpdateSystemSetting() {
  const refresh = useRefreshAfterWrite();
  return useMutation({
    mutationFn: (input: {
      key: string;
      value: SystemSettingInput;
      version: number;
    }) => updateSystemSetting(input.key, input.value, input.version),
    onSettled: refresh,
  });
}

export function useResetSystemSetting() {
  const refresh = useRefreshAfterWrite();
  return useMutation({
    mutationFn: (input: { key: string; version: number }) =>
      resetSystemSetting(input.key, input.version),
    onSettled: refresh,
  });
}

export function useTestLocalLLM() {
  return useMutation({
    mutationFn: (input: { baseUrl?: string; model?: string }) =>
      testLocalLLM(input.baseUrl, input.model),
  });
}
