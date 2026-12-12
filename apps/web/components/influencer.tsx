"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CheckCircle, Circle } from "@phosphor-icons/react";
import type { BlindOffer, Campaign } from "@contracts/types";
import { api } from "@/lib/api";
import { ApiError } from "@/lib/errors";
import { day, eur, moment, PLATFORM, submissionState } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { rememberVideo, sentVideos } from "@/lib/sent-videos";
import { captionHints } from "@/lib/rules";
import { Rules } from "./brand-event";
import { ClipCard } from "./clips";
import { useAccount } from "./shell";
import { Back, Badge, EventLogo, Ledger, VideoPicker, Waiting } from "./ui";

const TIKTOK_RESULT: Record<string, string> = {
  expired: "That TikTok link expired. Press Connect TikTok again.",
  access_denied: "You cancelled on TikTok. Nothing was connected.",
  already_connected: "That TikTok account is already connected to another HypeUp profile.",
  tiktok: "TikTok didn’t accept the connection. Try again in a moment.",
  no_code: "TikTok didn’t send a confirmation. Try again.",
};

/** Connect TikTok (fork experiment): proves the account is yours and lets HypeUp read your real views. */
function TikTokPanel() {
  const { data: connection, reload } = useLoad(() => api.tiktokStatus(), "tiktok");
  const { busy, message, run } = useAction();
  const [result, setResult] = useState<{ ok: boolean; text: string }>();
  useEffect(() => {  // TikTok sends people back to /influencer?tiktok=connected|error&reason=...
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get("tiktok");
    if (!outcome) return;
    setResult(outcome === "connected" ? { ok: true, text: "Your TikTok account is connected." }
      : { ok: false, text: TIKTOK_RESULT[params.get("reason") ?? ""] ?? "Connecting TikTok didn’t work. Try again." });
    window.history.replaceState(null, "", window.location.pathname);
  }, []);
  const connect = () => run(async () => { window.location.assign((await api.tiktokStart()).authorizeUrl); });
  const disconnect = () => run(async () => { await api.tiktokDisconnect(); setResult(undefined); await reload(); });
  return <section className="panel stack">
    <div className="between">
      <div><h2>TikTok account</h2><p className="muted">{connection?.connected
        ? `@${connection.username ?? "connected"}${connection.followers != null ? ` · ${connection.followers.toLocaleString()} followers` : ""}`
        : "Connect it so brands see your real numbers and your views are checked from TikTok."}</p></div>
      {connection?.connected
        ? <div className="row"><Badge tone="good">Connected</Badge><button className="button" disabled={busy} onClick={disconnect}>Disconnect</button></div>
        : <button className="button primary" disabled={busy || !connection} onClick={connect}>{busy ? "Opening TikTok…" : "Connect TikTok"}</button>}
    </div>
    {result && <p className={result.ok ? "notice" : "error"} role="status">{result.text}</p>}
    {message && <p className="error" role="alert">{message}</p>}
  </section>;
}

export function InfluencerEvents() {
  const { influencer } = useAccount();
  const { data: events, error, reload } = useLoad(() => api.campaigns(), "events", 5000);
  return <>
    <div className="page-header"><div><h1>Events</h1><p>Pick one, film a video, and get paid when it passes.</p></div></div>
    {influencer?.platform === "TIKTOK" && <TikTokPanel />}
    {!events ? <Waiting error={error} retry={reload} /> : events.length ? <div className="cards">{events.map(event => {
      const shared = event.tags.filter(tag => influencer?.tags.includes(tag));
      return <Link key={event.id} className="panel event-card" href={`/influencer/events/${event.id}`}>
        <div className="between"><EventLogo event={event} /><div className="figure" style={{ textAlign: "right" }}><strong>{eur(event.payoutPerVideoEur)}</strong><span>per video</span></div></div>
        <div className="stack tight"><h2>{event.title}</h2><p className="muted">{event.orgName} · until {day(event.endsAt)}</p></div>
        <p className="clamp">{event.description}</p>
        <div className="chips">{event.tags.map(tag => <span key={tag} className={shared.includes(tag) ? "chip on" : "chip"}>{tag}</span>)}</div>
      </Link>;
    })}</div> : <div className="panel empty"><p>No open events right now.</p></div>}
  </>;
}

export function InfluencerEvent({ id }: { id: string }) {
  const { data, error, reload } = useLoad(async () => {
    const [event, offers, clips] = await Promise.all([api.campaign(id), api.offers(), api.clips(id)]);
    return { event, offers: offers.filter(offer => offer.campaignId === id), clips };
  }, id, 5000);
  if (!data) return <Waiting error={error} retry={reload} />;
  const { event, offers, clips } = data;
  return <>
    <Back href="/influencer">All events</Back>
    <div className="page-header"><div className="row" style={{ flexWrap: "nowrap" }}><EventLogo event={event} />
      <div><h1>{event.title}</h1><p>{event.orgName} · until {day(event.endsAt)}</p></div></div></div>
    <div className="split">
      <SendVideo event={event} offer={offers.find(offer => offer.status === "ACCEPTED")} />
      <div className="stack">
        {offers.filter(offer => offer.status === "PENDING").map(offer => <OfferCard key={offer.id} offer={offer} onChange={reload} />)}
        <section className="panel stack">
          <h2>The brief</h2>
          <p className="prose">{event.description}</p>
          <Rules event={event} />
        </section>
      </div>
    </div>
    {clips.length > 0 && <section className="stack" style={{ marginTop: 26 }}>
      <h2>Clips from the event you can post</h2>
      <div className="clips">{clips.map(clip => <ClipCard key={clip.id} clip={clip} />)}</div>
    </section>}
  </>;
}

function SendVideo({ event, offer }: { event: Campaign; offer?: BlindOffer }) {
  const router = useRouter();
  const { user, influencer } = useAccount();
  const [video, setVideo] = useState<File>();
  const [caption, setCaption] = useState("");
  const [forOffer, setForOffer] = useState(true);
  const { busy, message, run } = useAction();
  const price = offer && forOffer ? offer.offeredPayoutEur : event.payoutPerVideoEur;
  const hints = captionHints(caption, event.rules);
  function submit(change: FormEvent<HTMLFormElement>) {
    change.preventDefault();
    const postUrl = String(new FormData(change.currentTarget).get("postUrl")).trim();
    if (video && influencer) run(async () => {
      const sent = await api.submit(video, {
        campaignId: event.id, platform: influencer.platform, caption: caption.trim(), ...(postUrl && { postUrl }), ...(offer && forOffer && { offerId: offer.id }),
      });
      rememberVideo(user.id, sent.id);
      router.push(`/influencer/videos/${sent.id}`);
    });
  }
  if (event.status === "CLOSED") return <section className="panel empty"><p>This event has ended and takes no new videos.</p></section>;
  return <form className="panel stack" onSubmit={submit}>
    <div className="between"><div><h2>Send your video</h2>{influencer && <p className="muted">For {PLATFORM[influencer.platform]}, as {influencer.handle}</p>}</div><div className="figure"><strong>{eur(price)}</strong></div></div>
    <VideoPicker label="Video" hint={`MP4, ${event.rules.minDurationSec}–${event.rules.maxDurationSec} seconds`} file={video} onPick={setVideo} />
    <label>Caption<textarea rows={3} value={caption} onChange={change => setCaption(change.target.value)} maxLength={2200} required placeholder="The caption you’ll post with the video" /></label>
    {hints.length > 0 && <div className="chips" aria-label="Caption needs">{hints.map(hint => <span key={hint.label} className={hint.done ? "chip done" : "chip"}>
      {hint.done ? <CheckCircle size={15} weight="fill" aria-label="Done:" /> : <Circle size={15} aria-label="Missing:" />}{hint.label}</span>)}</div>}
    <label><span>Link to the post <small>{event.rules.minViews ? "needed to count views" : "optional"}</small></span><input type="url" name="postUrl" placeholder="https://www.tiktok.com/@you/video/…" /></label>
    {offer && <label className="check"><input type="checkbox" checked={forOffer} onChange={change => setForOffer(change.target.checked)} />Use my accepted offer of {eur(offer.offeredPayoutEur)}</label>}
    {message && <p className="error" role="alert">{message}</p>}
    <button className="button primary" disabled={busy || !video}>{busy ? "Sending…" : "Send for checking"}</button>
  </form>;
}

function OfferCard({ offer, event, onChange }: { offer: BlindOffer; event?: Campaign; onChange: () => void }) {
  const { busy, message, run } = useAction();
  const answer = (choice: "accept" | "decline") => run(async () => { await api.answerOffer(offer.id, choice); onChange(); });
  return <section className="panel stack">
    <div className="between">
      <div><h2>{event ? event.title : "You have an offer"}</h2><p className="muted">{event ? `${event.orgName} · ` : ""}{moment(offer.createdAt)}</p></div>
      <div className="figure"><strong>{eur(offer.offeredPayoutEur)}</strong></div>
    </div>
    <p className="prose">{offer.message}</p>
    {offer.status === "PENDING" ? <div className="row">
      <button className="button primary" disabled={busy} onClick={() => answer("accept")}>Accept</button>
      <button className="button" disabled={busy} onClick={() => answer("decline")}>Decline</button>
    </div> : <div className="row">
      <Badge tone={offer.status === "ACCEPTED" ? "good" : "muted"}>{offer.status === "ACCEPTED" ? "Accepted" : "Declined"}</Badge>
      {offer.status === "ACCEPTED" && <Link className="button primary" href={`/influencer/events/${offer.campaignId}`}>Send the video</Link>}
    </div>}
    {message && <p className="error" role="alert">{message}</p>}
  </section>;
}

export function Offers() {
  const { data, error, reload } = useLoad(async () => {
    const offers = await api.offers();
    const ids = [...new Set(offers.map(offer => offer.campaignId))];
    const events = new Map((await Promise.all(ids.map(id => api.campaign(id)))).map(event => [event.id, event]));
    return { offers, events };
  }, "offers", 4000);
  return <>
    <div className="page-header"><div><h1>Offers</h1><p>Brands that picked you for a video.</p></div></div>
    {!data ? <Waiting error={error} retry={reload} /> : data.offers.length
      ? <div className="cards">{data.offers.map(offer => <OfferCard key={offer.id} offer={offer} event={data.events.get(offer.campaignId)} onChange={reload} />)}</div>
      : <div className="panel empty"><p>No offers yet. You can still send a video to any open event.</p><Link className="button primary" href="/influencer">See events</Link></div>}
  </>;
}

export function MyVideos() {
  const { user } = useAccount();
  const { data: rows, error, reload } = useLoad(async () => {
    const paid = (await api.myLedger()).flatMap(entry => entry.submissionId ?? []);
    const ids = [...new Set([...sentVideos(user.id), ...paid])];
    const found = await Promise.all(ids.map(async id => {
      try {
        const submission = await api.submission(id);
        return { submission, event: await api.campaign(submission.campaignId) };
      } catch (problem) {
        // A reset on the server removes old videos. Anything else is a real failure.
        if (problem instanceof ApiError && problem.status === 404) return null;
        throw problem;
      }
    }));
    return found.filter(row => row !== null).sort((a, b) => b.submission.submittedAt.localeCompare(a.submission.submittedAt));
  }, user.id, 4000);
  return <>
    <div className="page-header"><div><h1>My videos</h1></div></div>
    {!rows ? <Waiting error={error} retry={reload} /> : rows.length ? <section className="panel"><ul className="list">{rows.map(({ submission, event }) => {
      const { label, tone } = submissionState(submission, "INFLUENCER");
      return <li key={submission.id}>
        <Link className="main" href={`/influencer/videos/${submission.id}`}><strong>{event.title}</strong> <span className="muted">{moment(submission.submittedAt)}</span><span className="muted clamp">{submission.caption}</span></Link>
        <Badge tone={tone}>{label}</Badge>
      </li>;
    })}</ul></section> : <div className="panel empty"><p>Videos you send from this browser show up here.</p><Link className="button primary" href="/influencer">See events</Link></div>}
  </>;
}

export function WalletScreen() {
  const { influencer } = useAccount();
  const { data: rows, error, reload } = useLoad(() => api.myLedger(), "wallet", 3000);
  return <>
    <div className="page-header"><div><h1>Wallet</h1></div></div>
    <div className="stack">
      <section className="panel held"><div className="figure" aria-live="polite"><strong>{eur(influencer?.walletBalanceEur ?? 0)}</strong><span>earned after the HypeUp fee</span></div>
        <p className="muted">Payments are simulated in this version.</p></section>
      {!rows ? <Waiting error={error} retry={reload} /> : rows.length ? <section className="panel stack"><h2>Payouts</h2><Ledger rows={rows} viewer="INFLUENCER" /></section>
        : <div className="panel empty"><p>You’re paid here as soon as a video passes.</p><Link className="button primary" href="/influencer">See events</Link></div>}
    </div>
  </>;
}
