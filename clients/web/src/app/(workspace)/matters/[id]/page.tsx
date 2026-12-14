import { MatterDetail } from "@/features/matters/components/matters-pages";

export default async function Page({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <MatterDetail matterId={id} />;
}
