import type { Metadata } from "next";
import type { ReactNode } from "react";

import { PageContainer } from "@/components/layout/page-container";
import { SettingsNav } from "@/components/layout/settings-nav";
import { WorkspaceHotkeys } from "@/components/layout/workspace-hotkeys";

export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-background md:flex-row">
      <WorkspaceHotkeys />
      <SettingsNav />
      <main id="main-content" className="relative min-h-0 flex-1 overflow-y-auto">
        <PageContainer scroll={false}>{children}</PageContainer>
      </main>
    </div>
  );
}
