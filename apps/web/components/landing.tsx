"use client";

import "@fontsource/anton/latin-400.css";
import { useEffect, useState } from "react";
import { Dialog } from "./ui";
import { EventPreview } from "./event-preview";
import { useRouter } from "next/navigation";
import {
  ArrowRight, ArrowUpRight, Buildings, Camera, InstagramLogo, CheckCircle, Asterisk,
  ArrowsOutSimple, SealCheck, TiktokLogo, UsersThree, Wallet, FilmStrip, X, List,
} from "@phosphor-icons/react";
import type { AccountRole } from "@contracts/types";
import { ACCOUNTS, TEAM_ACCOUNT } from "@/lib/accounts";
import { api, clerkEnabled, isMock, writeSession } from "@/lib/api";
import { PLATFORM } from "@/lib/format";
import { ClerkGate, ClerkRoleActions } from "./clerk-auth";
import { useAction } from "@/lib/hooks";

const features = [
  {
    id: "creators", label: "Creator discovery", icon: UsersThree, image: "creators", role: "brands",
    title: "Meet creators who already speak to your audience",
    copy: "Describe your event and choose its tags. HypeUp suggests creators based on their interests, location and engagement.",
    detail: "Compare follower counts and past videos for your brand. Send a personal offer to reserve part of your event budget.",
  },
  {
    id: "studio", label: "Clip Studio", icon: FilmStrip, image: "concert", role: "brands",
    title: "Turn a live set into vertical clips",
    copy: "Upload a recording or connect a live feed. Find highlights, from a chorus drop to a crowd reaction.",
    detail: "Choose highlights or moments where your sponsor appears. Edit the opening line and share a vertical cut with creators at your event.",
  },
  {
    id: "checks", label: "Video checks", icon: SealCheck, image: "skate", role: "brands",
    title: "Check each video against your brief",
    copy: "Set rules for logo visibility, spoken phrases, hashtags and disclosure. Review the evidence behind each decision.",
    detail: "See the frames and captions behind the results. If a check needs your judgment, review the video and the available budget before approving.",
  },
  {
    id: "payouts", label: "Payouts", icon: Wallet, image: "wallet", role: "influencers",
    title: "Know what you’ll earn before you accept",
    copy: "See the brief, the fee and your estimated take-home pay together. Send your video when it’s ready.",
    detail: "Track the checks, fix a rejected video without losing your caption and follow each payment back to the event and video in your wallet.",
  },
];

function Features() {
  const [picked, setPicked] = useState<typeof features[number]>();
  return <section className="feature-section" id="how-it-works" aria-labelledby="features-title">
    <div className="section-lead"><h2 id="features-title">How it works<span>.</span></h2>
      <p>Find your people, turn footage into clips and follow every video from the brief to the payout.</p></div>
    <div className="feature-grid">{features.map(({ id, label, icon: Icon, image, title }, i) =>
      <article key={id} id={id} className={`feature feature-${id}`}>
        <div className="feature-label"><Icon size={20} weight="duotone" aria-hidden />{label}</div>
        <h3><button aria-haspopup="dialog" onClick={() => setPicked(features[i])}>{title}
          <span><ArrowsOutSimple size={19} weight="bold" aria-hidden /></span>
        </button></h3>
        <div className="feature-scene" aria-hidden>
          <img loading="lazy" src={`/feature-${image}.webp`} alt="" />
          {id === "creators" && <div className="feature-note">
            <UsersThree size={22} />Creator interests<strong>Music · Festivals · Nightlife</strong>
          </div>}
          {id === "studio" && <div className="feature-timeline"><FilmStrip size={18} />00:12
            <div>{Array.from({ length: 44 }, (_, n) => <i key={n} style={{ height: 4 + (n * n * 13) % 23 }} />)}</div>9:16</div>}
          {id === "checks" && <div className="feature-note"><CheckCircle weight="fill" size={23} />Caption checked<strong>#skatepark &nbsp; #ad</strong></div>}
          {id === "payouts" && <div className="feature-note"><Wallet size={22} />Example payout<strong>€108 take-home</strong><small>€120 offer − €12 fee</small></div>}
        </div>
      </article>)}</div>
    {picked && <Dialog title={picked.title} onClose={() => setPicked(undefined)}>
      <img className="feature-detail" src={`/feature-${picked.image}.webp`} alt="" />
      <p>{picked.copy}</p><p>{picked.detail}</p>
      <div className="row"><a className="button primary" href={"#" + picked.role} onClick={() => setPicked(undefined)}>
        {picked.role === "brands" ? "Try as a brand" : "Try as a creator"} <ArrowRight size={16} aria-hidden />
      </a><button className="button" onClick={() => setPicked(undefined)}>Close</button></div>
    </Dialog>}
  </section>;
}

function LandingNav() {
  const [menu, setMenu] = useState(false);
  return <header className="landing-nav" onKeyDown={event => { if (event.key === "Escape") setMenu(false); }}>
    <a href="#main"><img className="landing-logo" src="/logo.png" alt="HypeUp" width={430} height={144} /></a>
    <nav aria-label="Landing" className={menu ? "is-open" : ""} onClick={() => setMenu(false)}>
      <a href="#how-it-works">How it works</a>
      <a href="#preview">Try the tools</a>
      <a href="#brands">For brands</a>
      <a href="#influencers">For creators</a>
    </nav>
    <div className="landing-links">
      <a className="button primary" href="#accounts">Launch demo <ArrowUpRight weight="bold" size={18} aria-hidden /></a>
      <button aria-expanded={menu} aria-label="Navigation" onClick={() => setMenu(!menu)}>{menu ? <X size={21} /> : <List size={21} />}</button>
    </div>
  </header>;
}

export function Landing() {
  const router = useRouter();
  const { busy, message, run } = useAction();
  // One-click demo accounts only locally (or offline); a public site with Clerk uses real sign-in only.
  // Without Clerk configured they stay, or nobody could sign in.
  const [demo, setDemo] = useState(isMock || !clerkEnabled);
  const [jury, setJury] = useState<{ synthetic: boolean }>();
  useEffect(() => {
    if (["localhost", "127.0.0.1"].includes(window.location.hostname)) setDemo(true);
    // The public demo for the jury: the server says whether one-click demo accounts are switched on.
    api.authConfig().then(config => {
      if (config.demoLogin) setDemo(true);
      if (config.demoLogin && config.clerk) setJury({ synthetic: !!config.syntheticDemo });
    }).catch(() => undefined);
  }, []);

  const signIn = (userId: string, role: AccountRole) => run(async () => {
    writeSession(await api.login(userId));
    router.push(role === "BRAND" ? "/brand" : role === "ADMIN" ? "/admin" : "/influencer");
  });

  function accounts(role: AccountRole) {
    return <>
      {clerkEnabled && <ClerkRoleActions role={role} />}
      {demo && <div className="role-accounts">
      {ACCOUNTS.filter(account => account.role === role).map(account => {
        const Platform = account.platform === "TIKTOK" ? TiktokLogo : InstagramLogo;
        return <button key={account.userId} type="button" disabled={busy}
          onClick={() => signIn(account.userId, role)}>
          {role === "BRAND" ? <img src="/demo/volt.png" alt="" /> : <Platform size={23} aria-hidden />}
          <span>Continue as {account.name}<small>{account.detail}{account.platform && ` · ${PLATFORM[account.platform]}`}</small></span>
          <ArrowRight size={19} aria-hidden />
        </button>;
      })}
      </div>}
    </>;
  }

  return <div className="landing">
    <LandingNav />
    <main id="main" tabIndex={-1}>
      <section className="landing-hero">
        <div className="hero-art" aria-hidden><img src="/creator-stage.webp" alt="" fetchPriority="high" /></div>
        <div className="hero-copy">
          <h1>Your event.<br /><span>Their POV.<svg aria-hidden viewBox="0 0 530 46" preserveAspectRatio="none">
            <path d="M5 32 Q212 -4 519 11 Q365 13 154 36 Q283 14 504 18" />
          </svg></span></h1>
          <p>Connect with creators at your event. Set the brief, check their videos and pay for the ones that pass.</p>
          <div className="hero-actions">
            <a className="button primary" href="#brands">I’m a brand <ArrowUpRight weight="bold" size={20} aria-hidden /></a>
            <a className="button" href="#influencers">I’m a creator <ArrowUpRight weight="bold" size={20} aria-hidden /></a>
          </div>
        </div>
      </section>
      <nav className="feature-links" aria-label="Explore features">
        {features.map(({ id, label }) => <a key={id} href={"#" + id}><Asterisk weight="bold" aria-hidden />{label}</a>)}
        <a href="#preview"><Asterisk weight="bold" aria-hidden />Payout calculator</a>
      </nav>
      <Features />
      <section className="preview-section" aria-labelledby="dashboard-heading">
        <div className="section-lead"><h2 id="dashboard-heading">Try the tools<span>.</span></h2>
          <p>Estimate a creator’s take-home pay or check a caption against a sample brief.</p></div>
        <EventPreview />
      </section>
      <section id="accounts" className="role-section" tabIndex={-1} aria-labelledby="role-title">
        <h2 id="role-title">Choose your side<span>.</span></h2>
        {jury && <aside className="jury-guide" aria-label="For the jury">
          <strong>Judging HypeUp? Try it in one click, no sign-up:</strong>
          <ol>
            <li><b>Brand:</b> {jury.synthetic ? <button type="button" className="text-button" disabled={busy} onClick={() => signIn("usr_syn_brand_lumo", "BRAND")}>Continue as Lumo Sparkling</button> : <button type="button" className="text-button" disabled={busy} onClick={() => signIn("usr_brand_volt", "BRAND")}>Continue as VOLT Energy</button>} → Analytics, an event’s videos and their AI scorecards, Clip Studio → Export.</li>
            <li><b>Creator:</b> <button type="button" className="text-button" disabled={busy} onClick={() => signIn("usr_inf_andrei", "INFLUENCER")}>Continue as Andrei</button> → pick an event, send a short MP4 and watch the AI check it; Wallet and Analytics.</li>
            <li><b>HypeUp team:</b> <button type="button" className="text-button" disabled={busy} onClick={() => signIn(TEAM_ACCOUNT, "ADMIN")}>Open the platform view</button> → unit economics, funnel, benchmarks.</li>
          </ol>
          <small>{jury.synthetic ? "Demo data is synthetic: every brand, creator and number in it is invented. " : ""}Videos are checked by the real AI (Gemini and Deepgram). Sign-in with Google works for anyone. Connecting TikTok or YouTube works only for test accounts while our apps are in TikTok’s sandbox and Google’s testing mode, so we show it in the live demo.</small>
        </aside>}
        <div className="role-cards">
          <section className="role-card" id="brands" tabIndex={-1}>
            <h3><Buildings size={26} aria-hidden />I’m with a brand</h3>
            <p>Create an event, invite creators and review videos.</p>
            {accounts("BRAND")}
          </section>
          <section className="role-card" id="influencers" tabIndex={-1}>
            <h3><Camera size={26} aria-hidden />I’m an influencer</h3>
            <p>Find an event, send a video and track your earnings.</p>
            {accounts("INFLUENCER")}
          </section>
        </div>
        {clerkEnabled && <ClerkGate />}
        <p className="team-entry">HypeUp team? <button type="button" className="text-button" disabled={busy}
          onClick={() => signIn(TEAM_ACCOUNT, "ADMIN")}>Open the platform view</button></p>
        {message && <p className="error" role="alert">{message}</p>}
      </section>
    </main>
  </div>;
}
