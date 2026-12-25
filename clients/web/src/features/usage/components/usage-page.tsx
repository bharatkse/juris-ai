"use client";

import type { ReactNode } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { PAGES } from "@/config/pages";
import { useCapabilities } from "@/features/capabilities/queries";
import {
  SettingsTabs,
  type SettingsTabSpec,
} from "@/features/settings/components/settings-tabs";
import {
  TodayQuestions,
  UsageLimits,
} from "@/features/usage/components/my-usage";
import { QuotaEditor } from "@/features/usage/components/quota-editor";
import { UserUsageTable } from "@/features/usage/components/user-usage-table";

function AdminSection({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="space-y-3">
      <div>
        <h2 id={id} className="text-h2 font-semibold">
          {title}
        </h2>
        <p className="mt-1 text-body text-muted-foreground">{description}</p>
      </div>
      <div className="rounded-lg border border-border bg-surface px-4">
        {children}
      </div>
    </section>
  );
}

/** Settings → Usage: Overview | Today (everyone), Limits | By user (managers). */
export function UsagePage() {
  const capabilities = useCapabilities();
  const canManage = capabilities.data?.can_manage_settings ?? false;
  const tabs: SettingsTabSpec[] = [
    { id: "overview", label: "Overview", content: () => <UsageLimits /> },
    { id: "today", label: "Today", content: () => <TodayQuestions /> },
  ];
  if (canManage) {
    tabs.push(
      {
        id: "limits",
        label: "Limits",
        content: () => (
          <AdminSection
            id="usage-limits-admin"
            title="Usage limits"
            description="Daily and weekly limits for every user. Changes apply to the next question."
          >
            <QuotaEditor />
          </AdminSection>
        ),
      },
      {
        id: "users",
        label: "By user",
        content: () => (
          <AdminSection
            id="usage-by-user"
            title="Usage by user"
            description="Tokens each user has counted in a day or a week, most used first."
          >
            <UserUsageTable />
          </AdminSection>
        ),
      },
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={PAGES.usage.title}
        description="How much of your daily and weekly allowance you have used."
      />
      <SettingsTabs tabs={tabs} label="Usage sections" idBase="usage" />
    </div>
  );
}
