import Link from "next/link";
import type { ReactNode } from "react";

/** Plain page for Terms and Privacy (needed by TikTok's app registration). Fork experiment. */
export function LegalPage({ title, updated, children }: { title: string; updated: string; children: ReactNode }) {
  return <main id="main" style={{ maxWidth: 760, margin: "0 auto", padding: "48px 24px 80px" }}>
    <Link href="/"><img src="/logo.png" alt="HypeUp" width={120} height={40} /></Link>
    <article className="panel stack" style={{ marginTop: 24 }}>
      <h1>{title}</h1>
      <p className="muted">Last updated {updated}. HypeUp is a prototype built at Hackstage 2026 and is in testing.</p>
      {children}
    </article>
  </main>;
}
