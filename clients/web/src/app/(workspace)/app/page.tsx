import { EmptyWorkspace } from "@/features/conversations/components/empty-workspace";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("newChat");

export default function WorkspacePage() {
  return <EmptyWorkspace />;
}
