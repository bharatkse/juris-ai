import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { PAGES, pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("approvals");

export default function ApprovalsPage() {
  return (
    <PageContainer>
      <PageHeader {...PAGES.approvals} />
    </PageContainer>
  );
}
