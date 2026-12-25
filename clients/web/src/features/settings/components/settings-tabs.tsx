"use client";

import { Suspense, useState, type ReactNode } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { TabList, TabPanel } from "@/components/ui/tabs";
import {
  UnsavedChangesProvider,
  useHasUnsavedChanges,
} from "@/features/settings/unsaved-changes";

export interface SettingsTabSpec {
  id: string;
  label: string;
  /** Rendered only while its tab is selected, so each tab loads its own data. */
  content: () => ReactNode;
}

/** The selected tab: `?tab=` when it names a listed tab, else the first. */
export function selectedTab<T extends { id: string }>(
  tabs: readonly T[],
  param: string | null,
): T | undefined {
  return tabs.find((tab) => tab.id === param) ?? tabs[0];
}

/**
 * A settings page's sections as tabs, sized so each fits the screen. The
 * URL holds the tab (`?tab=…`, the first tab when absent or unknown), so a
 * deep link opens it. Switching away from an unsaved edit asks first.
 */
export function SettingsTabs(props: {
  tabs: readonly SettingsTabSpec[];
  /** The tablist's accessible name. */
  label: string;
  idBase: string;
}) {
  // useSearchParams needs a Suspense boundary on a prerendered page.
  return (
    <Suspense fallback={null}>
      <UnsavedChangesProvider>
        <Tabs {...props} />
      </UnsavedChangesProvider>
    </Suspense>
  );
}

function Tabs({
  tabs,
  label,
  idBase,
}: {
  tabs: readonly SettingsTabSpec[];
  label: string;
  idBase: string;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const params = useSearchParams();
  const hasUnsaved = useHasUnsavedChanges();
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  const selected = selectedTab(tabs, params.get("tab"));
  if (!selected) return null;

  return (
    <div className="space-y-6">
      <TabList
        items={tabs.map((tab) => ({
          id: tab.id,
          label: tab.label,
          href: `${pathname}?tab=${tab.id}`,
        }))}
        selectedId={selected.id}
        label={label}
        idBase={idBase}
        onActivate={(tab, event) => {
          if (!hasUnsaved()) return;
          event.preventDefault();
          setPendingHref(tab.href);
        }}
      />
      <TabPanel idBase={idBase} selectedId={selected.id}>
        {selected.content()}
      </TabPanel>
      <ConfirmDialog
        open={pendingHref !== null}
        onOpenChange={(open) => {
          if (!open) setPendingHref(null);
        }}
        title="Discard unsaved changes?"
        description="A change on this tab isn't saved yet. Switching tabs drops it."
        confirmLabel="Discard and switch"
        onConfirm={() => {
          if (pendingHref) router.push(pendingHref, { scroll: false });
          setPendingHref(null);
        }}
      />
    </div>
  );
}
