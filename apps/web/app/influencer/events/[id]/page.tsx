import { InfluencerEvent } from "@/components/influencer";

export default async function Page({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ retry?: string }> }) {
  return <InfluencerEvent id={(await params).id} retry={(await searchParams).retry} />;
}
