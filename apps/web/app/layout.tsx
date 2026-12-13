import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "@fontsource-variable/dm-sans";
import { ClerkProvider } from "@clerk/nextjs";
import { ClerkBridge } from "@/components/clerk-auth";
import "./globals.css";
import "./workspace.css";
import "./landing.css";
import "./data-label.css";

// Clerk sign-in (fork) only when a publishable key is configured; otherwise demo / offline sign-in as before.
const clerkKey = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;

export const metadata: Metadata = {
  title: "HypeUp",
  description: "Brands run events, influencers send videos, and only videos that follow the rules get paid.",
};
export const viewport: Viewport = { themeColor: "#f8f8fc" };

/** Says on every page that the numbers are not real, e.g. "Simulated data" (apps/api/demo_data/README.md). */
const dataLabel = process.env.NEXT_PUBLIC_DATA_LABEL;

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return <html lang="en"><body>
    {dataLabel && <p className="data-label">{dataLabel}</p>}
    {clerkKey ? <ClerkProvider publishableKey={clerkKey}><ClerkBridge />{children}</ClerkProvider> : children}
  </body></html>;
}
