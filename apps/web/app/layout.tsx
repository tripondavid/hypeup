import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { ClerkProvider } from "@clerk/nextjs";
import { ClerkBridge } from "@/components/clerk-auth";
import "./globals.css";

// Clerk sign-in (fork) only when a publishable key is configured; otherwise demo / offline sign-in as before.
const clerkKey = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;

export const metadata: Metadata = {
  title: "HypeUp",
  description: "Brands run events, influencers send videos, and only videos that follow the rules get paid.",
};
export const viewport: Viewport = { themeColor: "#f6f3fd" };

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return <html lang="en"><body>
    {clerkKey ? <ClerkProvider publishableKey={clerkKey}><ClerkBridge />{children}</ClerkProvider> : children}
  </body></html>;
}
