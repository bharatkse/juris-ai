import { MatterDetail } from "@/features/matters/components/matters-pages";
import { pageMetadata } from "@/config/pages";

export const metadata = pageMetadata("matter");

export default async function Page({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <MatterDetail matterId={id} />;
}
