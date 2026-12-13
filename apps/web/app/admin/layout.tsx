import { Suspense, type ReactNode } from "react";
import { Shell } from "@/components/shell";

export default function TeamLayout({ children }: { children: ReactNode }) {
  return <Suspense><Shell role="ADMIN">{children}</Shell></Suspense>;
}
