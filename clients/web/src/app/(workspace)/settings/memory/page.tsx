import { MemoryWorkspace } from "@/features/memory/components/memory-workspace";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("memory");

export default function Page() {
  return <MemoryWorkspace />;
}
