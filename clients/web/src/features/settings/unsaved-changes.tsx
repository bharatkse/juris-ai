"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  type ReactNode,
} from "react";

interface UnsavedChanges {
  set: (key: string, dirty: boolean) => void;
  any: () => boolean;
}

const UnsavedChangesContext = createContext<UnsavedChanges | null>(null);

/**
 * Collects the edits a settings page holds but hasn't saved yet (a provider
 * picked with no model, a key typed but not sent), so its tabs can warn
 * before switching. A ref, not state: nothing re-renders as edits come and go.
 */
export function UnsavedChangesProvider({ children }: { children: ReactNode }) {
  const dirty = useRef(new Set<string>());
  const set = useCallback((key: string, value: boolean) => {
    if (value) dirty.current.add(key);
    else dirty.current.delete(key);
  }, []);
  const any = useCallback(() => dirty.current.size > 0, []);
  const value = useMemo(() => ({ set, any }), [set, any]);
  return (
    <UnsavedChangesContext.Provider value={value}>
      {children}
    </UnsavedChangesContext.Provider>
  );
}

/** Report this component's unsaved edit. A no-op outside a provider. */
export function useUnsavedChange(dirty: boolean): void {
  const context = useContext(UnsavedChangesContext);
  const key = useId();
  useEffect(() => {
    context?.set(key, dirty);
    return () => context?.set(key, false);
  }, [context, key, dirty]);
}

/** Whether anything under the provider holds an unsaved edit right now. */
export function useHasUnsavedChanges(): () => boolean {
  const context = useContext(UnsavedChangesContext);
  return context?.any ?? (() => false);
}
