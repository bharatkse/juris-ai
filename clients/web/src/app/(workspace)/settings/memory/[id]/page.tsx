import { MemoryWorkspace } from "@/features/memory/components/memory-workspace";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("memory");

export default async function Page({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <MemoryWorkspace selectedId={id} />;
}
