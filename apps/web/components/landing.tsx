"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Buildings, CaretRight, CheckCircle, Megaphone, Play, SealCheck, UserCircle, UsersThree } from "@phosphor-icons/react";
import type { AccountRole } from "@contracts/types";
import { ACCOUNTS } from "@/lib/accounts";
import { api, clerkEnabled, isMock, writeSession } from "@/lib/api";
import { ClerkGate, ClerkRoleActions } from "./clerk-auth";
import { useAction } from "@/lib/hooks";

// Hero artwork, served from web/public.
const heroImage = "/hero-background.png";

// Settings for the liquid glass panel behind the title (@ybouane/liquidglass).
const titleGlass = {
  refraction: 1,
  chromAberration: 0.14,
  edgeHighlight: 0.35,
  specular: 1,
  fresnel: 1.2,
  blurAmount: 0.18,
  cornerRadius: 40,
  zRadius: 36,
  saturation: 0.6,
  brightness: -0.1,
  tintStrength: 0.35,
  shadowOpacity: 0.3,
  shadowSpread: 22,
  shadowOffsetY: 8,
};

function reveal(target: RefObject<HTMLElement | null>) {
  // An instant jump: the glass re-captures the hero as it moves, which can cancel a smooth scroll midway.
  target.current?.focus({ preventScroll: true });
  target.current?.scrollIntoView({ block: "start" });
}

export function Landing() {
  const roles = useRef<HTMLElement>(null);
  const steps = useRef<HTMLElement>(null);
  const router = useRouter();
  const { busy, message, run } = useAction();
  useEffect(() => { if (window.location.hash === "#accounts") reveal(roles); }, []);
  // One-click demo accounts only locally (or offline); a public site with Clerk uses real sign-in only.
  // Without Clerk configured they stay, or nobody could sign in.
  const [demo, setDemo] = useState(isMock || !clerkEnabled);
  useEffect(() => { if (["localhost", "127.0.0.1"].includes(window.location.hostname)) setDemo(true); }, []);

  const signIn = (userId: string, role: AccountRole) => run(async () => {
    writeSession(await api.login(userId));
    router.push(role === "BRAND" ? "/brand" : "/influencer");
  });
  const accounts = (role: AccountRole) => <>
    {clerkEnabled && <ClerkRoleActions role={role} />}
    {demo && <div className="role-accounts">
      {ACCOUNTS.filter(account => account.role === role).map((account, i) => <button key={account.userId} type="button" disabled={busy}
        className={i || clerkEnabled ? "button" : "button primary"} onClick={() => signIn(account.userId, role)}>Continue as {account.name}<small>{clerkEnabled ? "Demo account" : account.detail}</small></button>)}
    </div>}
  </>;

  return <div className="landing">
    <header className="landing-nav">
      <img className="landing-logo" src="/logo.png" alt="HypeUp" width={430} height={144} />
      <nav aria-label="Landing">
        <button type="button" onClick={() => reveal(steps)}>How it works</button>
        <button type="button" onClick={() => reveal(roles)}>Influencers</button>
        <button type="button" onClick={() => reveal(roles)}>Brands</button>
      </nav>
      <button type="button" className="button primary" onClick={() => reveal(roles)}>Get Started</button>
    </header>
    <main id="main" tabIndex={-1}>
      <Hero onStart={() => reveal(roles)} onTour={() => reveal(steps)} steps={steps} />
      <section className="role-section" ref={roles} tabIndex={-1} aria-labelledby="role-title">
        <h2 id="role-title">How will you use HypeUp?</h2>
        <div className="role-cards">
          <div className="role-card">
            <span className="role-symbol"><Buildings size={28} aria-hidden /></span>
            <h3>I’m with a brand</h3>
            <p>Create an event, invite influencers, and pay only for videos that follow your rules.</p>
            {accounts("BRAND")}
          </div>
          <div className="role-card">
            <span className="role-symbol"><UserCircle size={28} aria-hidden /></span>
            <h3>I’m an influencer</h3>
            <p>Pick an event, send your video, and get paid when it passes.</p>
            {accounts("INFLUENCER")}
          </div>
        </div>
        {clerkEnabled && <ClerkGate />}
        {message && <p className="error" role="alert">{message}</p>}
      </section>
    </main>
  </div>;
}

function Hero({ onStart, onTour, steps }: { onStart: () => void; onTour: () => void; steps: RefObject<HTMLElement | null> }) {
  const hero = useRef<HTMLElement>(null);
  const glass = useRef<HTMLDivElement>(null);
  const [image, setImage] = useState<"loading" | "ready" | "missing">("loading");
  const [live, setLive] = useState(false);

  // The library snapshots the hero image once and refracts it in WebGL, so scrolling stays cheap.
  useEffect(() => {
    const root = hero.current;
    const panel = glass.current;
    if (image !== "ready" || !root || !panel) return;
    let cancelled = false;
    let instance: { destroy(): void } | undefined;
    import("@ybouane/liquidglass").then(({ LiquidGlass }) => {
      if (cancelled) return;
      return LiquidGlass.init({ root, glassElements: [panel], defaults: titleGlass }).then(glassInstance => {
        if (cancelled) { glassInstance.destroy(); return; }
        instance = glassInstance;
        root.style.removeProperty("user-select");
        root.style.removeProperty("-webkit-user-select");
        setLive(true);
      });
    }).catch(() => undefined);
    return () => { cancelled = true; instance?.destroy(); setLive(false); };
  }, [image]);

  return <section className="landing-hero" ref={hero}>
    {image !== "missing" && <img className="hero-image" src={heroImage} alt="" aria-hidden="true" draggable={false}
      // The image may finish (or fail) before React attaches its handlers.
      ref={element => { if (element?.complete && image === "loading") setImage(element.naturalWidth ? "ready" : "missing"); }}
      onLoad={() => setImage("ready")} onError={() => setImage("missing")} />}
    <div className={live ? "hero-glass live" : "hero-glass"} ref={glass}>
      <span className="hero-glass-tint" aria-hidden="true" />
      <h1 className="hero-title"><span>Where brands and</span> <span>creators meet momentum.</span></h1>
    </div>
    <p className="hero-lede">Find the right creators for your event, <strong>check every video</strong>, and pay only for <strong>the ones that follow your rules</strong>.</p>
    {/* Sits below the hands in the artwork. */}
    <div className="hero-actions">
      <button type="button" className="button primary" onClick={onStart}>Get Started <ArrowRight size={17} aria-hidden /></button>
      <button type="button" className="button" onClick={onTour}><Play size={14} weight="fill" aria-hidden /> See how it works</button>
    </div>
    <section className="momentum-steps" ref={steps} tabIndex={-1} aria-label="How HypeUp works">
      <div className="momentum-step"><span><Megaphone size={19} aria-hidden /></span><div><h2>Event published</h2><p>Rules and budget are set</p></div></div>
      <CaretRight className="momentum-arrow" size={18} aria-hidden />
      <div className="momentum-step"><span><UsersThree size={19} aria-hidden /></span><div><h2>Creator matched</h2><p>Same audience, same city</p></div></div>
      <CaretRight className="momentum-arrow" size={18} aria-hidden />
      <div className="momentum-step"><span><SealCheck size={19} aria-hidden /></span><div><h2>Video verified <CheckCircle className="momentum-check" size={16} weight="fill" aria-hidden /></h2><p>The creator gets paid</p></div></div>
    </section>
  </section>;
}
