"use client";

import { PageHeader } from "@/components/layout/page-header";
import { PAGES } from "@/config/pages";
import { useCapabilities } from "@/features/capabilities/queries";
import { MyUsage } from "@/features/usage/components/my-usage";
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
  children: React.ReactNode;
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

export function UsagePage() {
  const capabilities = useCapabilities();
  const canManage = capabilities.data?.can_manage_settings ?? false;

  return (
    <div className="space-y-10">
      <PageHeader
        title={PAGES.usage.title}
        description="How much of your daily and weekly allowance you have used."
      />
      <MyUsage />
      {canManage ? (
        <>
          <AdminSection
            id="usage-limits-admin"
            title="Usage limits"
            description="Daily and weekly limits for every user. Changes apply to the next question."
          >
            <QuotaEditor />
          </AdminSection>
          <AdminSection
            id="usage-by-user"
            title="Usage by user"
            description="Tokens each user has counted in a day or a week, most used first."
          >
            <UserUsageTable />
          </AdminSection>
        </>
      ) : null}
    </div>
  );
}
