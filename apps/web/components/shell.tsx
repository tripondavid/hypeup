"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { CalendarBlank, ChartBar, Compass, EnvelopeSimple, FilmSlate, Plus, Swap, Wallet } from "@phosphor-icons/react";
import type { AccountRole, Influencer, User } from "@contracts/types";
import { api, isMock, readSession } from "@/lib/api";
import { ClerkSignOut } from "./clerk-auth";
import { ApiError } from "@/lib/errors";
import { useLoad } from "@/lib/hooks";
import { MockApi } from "@/lib/mock";
import { Waiting } from "./ui";

type Account = { user: User; influencer?: Influencer; refresh: () => void };
const AccountContext = createContext<Account | null>(null);
export const useAccount = () => useContext(AccountContext)!;

const LINKS = {
  BRAND: [
    { href: "/brand", label: "Events", icon: CalendarBlank },
    { href: "/brand/discovery", label: "Discovery", icon: Compass },
    { href: "/brand/clips", label: "Clip Studio", icon: FilmSlate },
    { href: "/brand/events/new", label: "New event", icon: Plus },
    { href: "/brand/wallet", label: "Wallet", icon: Wallet },
    { href: "/brand/analytics", label: "Analytics", icon: ChartBar },
  ],
  INFLUENCER: [
    { href: "/influencer", label: "Events", icon: CalendarBlank },
    { href: "/influencer/offers", label: "Offers", icon: EnvelopeSimple },
    { href: "/influencer/videos", label: "My videos", icon: FilmSlate },
    { href: "/influencer/wallet", label: "Wallet", icon: Wallet },
    { href: "/influencer/analytics", label: "Analytics", icon: ChartBar },
  ],
  ADMIN: [
    { href: "/admin", label: "Platform", icon: ChartBar },
  ],
};

export function Shell({ role, children }: { role: AccountRole; children: ReactNode }) {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (readSession()?.user.role === role) setReady(true);
    else router.replace("/#accounts");
  }, [role, router]);
  return ready ? <Workspace role={role}>{children}</Workspace> : <Waiting />;
}

function Workspace({ role, children }: { role: AccountRole; children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const { data: me, error, reload } = useLoad(() => api.me().catch(problem => {
    // After a data reset the saved sign-in may be gone.
    if (problem instanceof ApiError && problem.status === 401) router.replace("/#accounts");
    throw problem;
  }), "me", 4000);
  const { data: offers } = useLoad(() => role === "INFLUENCER" ? api.offers() : Promise.resolve([]), `offers ${role} ${path}`, 4000);
  const waiting = offers?.filter(offer => offer.status === "PENDING").length ?? 0;
  const links = LINKS[role];
  // Pages under an event or a video still belong to the first or third link.
  const current = links.find(link => link.href === path)?.href ?? (path.startsWith("/influencer/videos") ? "/influencer/videos" : links[0].href);

  async function reset() {
    if (!window.confirm("Put the demo data back to the start? Events, offers and videos added here are removed.")) return;
    await (api as MockApi).reset();
    window.location.assign(links[0].href);
  }

  return <div className="app-shell">
    <a className="skip" href="#main">Skip to content</a>
    <aside className="sidebar">
      <Link className="wordmark" href="/"><img src="/logo.png" alt="HypeUp" width={96} height={32} /></Link>
      <nav aria-label="Main">{links.map(({ href, label, icon: Icon }) => <Link key={href} href={href} aria-current={current === href ? "page" : undefined}>
        <Icon size={20} weight={current === href ? "duotone" : "regular"} aria-hidden /> {label}
        {href.endsWith("/offers") && waiting > 0 && <span className="nav-count" aria-label={`${waiting} waiting`}>{waiting}</span>}
      </Link>)}</nav>
      <div className="account">
        {me && <span className="who">
          <span className="avatar" aria-hidden>{me.user.displayName.slice(0, 1)}</span>
          <span><strong>{me.user.displayName}</strong><span className="muted">{me.influencer?.handle ?? "Brand"}</span></span>
        </span>}
        {isMock && <button className="text-button quiet" onClick={reset}>Reset demo data</button>}
        {readSession()?.clerk ? <ClerkSignOut /> : <Link className="text-button" href="/#accounts"><Swap size={16} aria-hidden />Switch account</Link>}
      </div>
    </aside>
    <main id="main" tabIndex={-1}>
      {me ? <AccountContext.Provider value={{ ...me, refresh: reload }}>{children}</AccountContext.Provider> : <Waiting error={error} retry={reload} />}
    </main>
  </div>;
}
