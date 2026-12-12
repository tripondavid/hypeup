import { ClipStudio } from "@/components/clips";

export default async function Page({ searchParams }: { searchParams: Promise<{ event?: string }> }) {
  return <ClipStudio selected={(await searchParams).event} />;
}
