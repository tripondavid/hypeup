"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CheckCircle, Circle } from "@phosphor-icons/react";
import type { BlindOffer, Campaign, Influencer, Submission, VerifiedAccount } from "@contracts/types";
import { api } from "@/lib/api";
import { eventRules, ruleOf, type Rule } from "@/lib/event-rules";
import { day, eur, moment, PLATFORM, submissionState } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { videoLength } from "@/lib/media";
import { earnings, complete, FEE_PCT, videosLeft } from "@/lib/payouts";
import { captionHints, captionWithRequirements } from "@/lib/rules";
import { Rules } from "./brand-event";
import { EventCover, EventList } from "./event-list";
import { ClipGroups } from "./clips";
import { useAccount } from "./shell";
import { Back, Badge, EventLogo, VideoPicker, Waiting } from "./ui";
import { VerifiedMark, VerifiedStats } from "./verified";
import { SharePanel } from "./publish";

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

const YOUTUBE_RESULT: Record<string, string> = {
  expired: "That YouTube link expired. Press Connect YouTube again.",
  access_denied: "You cancelled on Google. Nothing was connected.",
  already_connected: "That YouTube channel is already connected to another HypeUp profile.",
  no_channel: "That Google account has no YouTube channel. Pick the account that owns your channel.",
  youtube: "Google didn’t accept the connection. Try again in a moment.",
  no_code: "Google didn’t send a confirmation. Try again.",
};

/** Connect YouTube (fork): read-only. Proves the channel is yours and shows brands its real subscribers and views. */
function YouTubePanel() {
  const { data: connection, reload } = useLoad(() => api.youtubeStatus(), "youtube");
  const { busy, message, run } = useAction();
  const [result, setResult] = useState<{ ok: boolean; text: string }>();
  useEffect(() => {  // Google sends people back to /influencer?youtube=connected|error&reason=...
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get("youtube");
    if (!outcome) return;
    setResult(outcome === "connected" ? { ok: true, text: "Your YouTube channel is connected." }
      : { ok: false, text: YOUTUBE_RESULT[params.get("reason") ?? ""] ?? "Connecting YouTube didn’t work. Try again." });
    window.history.replaceState(null, "", window.location.pathname);
  }, []);
  const connect = () => run(async () => { window.location.assign((await api.youtubeStart()).authorizeUrl); });
  const disconnect = () => run(async () => { await api.youtubeDisconnect(); setResult(undefined); await reload(); });
  const facts = connection?.connected ? [
    connection.handle ?? connection.title,
    connection.subscribers != null ? `${connection.subscribers.toLocaleString()} subscribers` : undefined,
    connection.views != null ? `${connection.views.toLocaleString()} views` : undefined,
  ].filter(Boolean).join(" · ") : "";
  return <section className="panel stack">
    <div className="between">
      <div><h2>YouTube channel</h2><p className="muted">{connection?.connected
        ? facts : "Connect it so brands see your channel’s real subscribers and views, and to upload videos you choose as private."}</p></div>
      {connection?.connected
        ? <div className="row"><Badge tone="good">Connected</Badge><button className="button" disabled={busy} onClick={disconnect}>Disconnect</button></div>
        : <button className="button primary" disabled={busy || !connection} onClick={connect}>{busy ? "Opening Google…" : "Connect YouTube"}</button>}
    </div>
    {result && <p className={result.ok ? "notice" : "error"} role="status">{result.text}</p>}
    {message && <p className="error" role="alert">{message}</p>}
  </section>;
}

/** The influencer's profile as HypeUp sees it. Tags are read-only: HypeUp sets them from the profile. */
function ProfileTags({ influencer }: { influencer: Influencer }) {
  const facts = [influencer.handle, PLATFORM[influencer.platform], influencer.zone, `${influencer.followers.toLocaleString()} followers`];
  return <section className="panel stack tight" aria-label="Your profile">
    <div className="between">
      <div><h2>Your tags</h2><p className="muted">{facts.filter(Boolean).join(" · ")}</p></div>
    </div>
    {influencer.tags.length
      ? <div className="chips">{influencer.tags.map(tag => <span key={tag} className="chip on">{tag}</span>)}</div>
      : <p className="muted">No tags yet. Brands still find you through your verified accounts below.</p>}
    <p className="muted">HypeUp sets these from your profile, and brands find you by them. Events that share a tag are highlighted below.</p>
    <BrandView influencer={influencer} />
  </section>;
}

/** What brands see next to your name: the verified check and the numbers from TikTok or YouTube. */
function BrandView({ influencer }: { influencer: Influencer }) {
  const { data } = useLoad(async () => {
    const [tiktok, youtube] = await Promise.allSettled([api.tiktokStatus(), api.youtubeStatus()]);
    const accounts: VerifiedAccount[] = [];
    if (tiktok.status === "fulfilled" && tiktok.value.connected && tiktok.value.username)
      accounts.push({ platform: "TIKTOK", handle: `@${tiktok.value.username}`, audience: tiktok.value.followers });
    if (youtube.status === "fulfilled" && youtube.value.connected && (youtube.value.handle || youtube.value.title))
      accounts.push({ platform: "YOUTUBE", handle: (youtube.value.handle || youtube.value.title)!, audience: youtube.value.subscribers });
    return accounts;
  }, "brand-view", 15000);
  if (!data) return null;
  return <div className="stack tight">
    <span className="muted">How brands see you</span>
    {data.length
      ? <div><strong>{influencer.handle}</strong><VerifiedMark accounts={data} /> <VerifiedStats accounts={data} /></div>
      : <p className="muted">Connect TikTok or YouTube below to be shown as verified.</p>}
  </div>;
}

export function InfluencerEvents() {
  const { influencer } = useAccount();
  const { data: events, error, reload } = useLoad(() => api.campaigns(), "events", 5000);
  return <>
    <div className="page-header"><h1>Discover events</h1>
      <Link href="/influencer/wallet" className="balance-link">Wallet <strong>{eur(influencer?.walletBalanceEur ?? 0)}</strong></Link>
    </div>
    {influencer && <ProfileTags influencer={influencer} />}
    {influencer?.platform === "TIKTOK" && <TikTokPanel />}
    {influencer && <YouTubePanel />}
    {!events ? <Waiting error={error} retry={reload} /> : events.length ? <EventList events={events} interests={influencer?.tags ?? []} /> : <div className="panel empty"><p>No open events right now.</p></div>}
  </>;
}

function PayDetails({ gross }: { gross: number }) {
  const { fee, net } = earnings(gross);
  return <div className="take-home">
    <strong>{eur(net)} take-home per video</strong>
    <p>{eur(gross)} gross − {eur(fee)} estimated fee ({FEE_PCT}%)</p>
  </div>;
}

function inProgress(offer: BlindOffer, videos: Submission[]) {
  const pending = videos.filter(v => v.offerId === offer.id && v.status !== "REJECTED" && !v.payoutStatus);
  return pending.length + (offer.videosPaid ?? 0) >= (offer.videoCount ?? 1) ? pending[0] : undefined;
}

export function InfluencerEvent({ id, retry }: { id: string; retry?: string }) {
  const { influencer } = useAccount();
  const [picked, setPicked] = useState<{ id?: string }>(); // the first rule has no id
  const { data: original, error: retryError, reload: retryLoad } = useLoad(async () => {
    if (!retry) return null;
    const video = await api.submission(retry);
    if (video.influencerId !== influencer?.id || video.status !== "REJECTED" || video.campaignId !== id) {
      throw new Error("This video cannot be resubmitted for this event.");
    }
    return video;
  }, JSON.stringify([id, retry, influencer?.id]));
  const { data, error, reload } = useLoad(async () => {
    const [event, all, clips, videos] = await Promise.all([api.campaign(id), api.offers(), api.clips(id), api.mySubmissions()]);
    return { event, offers: all.filter(offer => offer.campaignId === id), clips, videos };
  }, id, 5000);
  if (!data) return <Waiting error={error} retry={reload} />;
  if (retry && !original) return <Waiting error={retryError} retry={retryLoad} />;
  const { event, offers, clips, videos } = data;
  const rules = eventRules(event);
  const accepted = offers.find(o => o.status === "ACCEPTED" && !complete(o));
  const pending = offers.filter(o => o.status === "PENDING" && event.status === "OPEN");
  const checking = accepted && inProgress(accepted, videos);
  // An offer and a resubmitted video keep their rule. Otherwise the creator picks one.
  const fixed = accepted ?? original;
  const room = (option: Rule) => videosLeft(event, option.id, videos, offers);
  const choice = picked ?? rules.find(option => room(option).left > 0);
  const rule = ruleOf(event, fixed ? fixed.ruleId : choice?.id);
  const limit = room(rule);
  const full = !accepted && event.status === "OPEN" && limit.left === 0;
  return <>
    <Back href="/influencer">All events</Back>
    <EventCover event={event} className="event-banner" eager />
    <div className="page-header"><div className="row" style={{ flexWrap: "nowrap" }}><EventLogo event={event} />
      <div><h1>{event.title}</h1><p>{event.orgName} · until {day(event.endsAt)}</p></div></div></div>
    <div className="split">
      <div className="stack">
        <section className="panel stack" id="brief">
          <h2>The brief</h2>
          <p className="prose">{event.description}</p>
          {rules.length > 1 && !fixed && <fieldset>
            <legend>What do you want to make?</legend>
            <div className="rule-choice">{rules.map(option => <button key={option.id ?? "first"} type="button" aria-pressed={option.id === rule.id} onClick={() => setPicked({ id: option.id })}>
              <strong>{option.name}</strong><span>{room(option).left ? `${eur(earnings(option.payoutPerVideoEur).net)} take-home` : room(option).waiting.length ? "Already sent" : "Already done"}</span>
            </button>)}</div>
          </fieldset>}
          {rules.length > 1 && fixed && <h3>{rule.name}</h3>}
          {!pending.length && !full && <PayDetails gross={accepted?.offeredPayoutEur ?? rule.payoutPerVideoEur} />}
          <Rules event={event} rules={rule.rules} />
        </section>
      </div>
      <div className="stack">
        {pending.map(offer => <OfferCard key={offer.id} offer={offer} videos={videos} onChange={reload} />)}
        {pending.length > 0 && !accepted && <p className="muted">Accept or decline the offer to send a video for this event.</p>}
        {full && !pending.length && <LimitReached event={event} limit={limit} others={rules.filter(option => option !== rule && room(option).left > 0)} />}
        {checking ? <section className="panel stack"><h2>{submissionState(checking, "INFLUENCER").label}</h2>
          <Link className="text-button" href={`/influencer/videos/${checking.id}`}>View video status</Link>
        </section> : !pending.length && !full &&
          <SendVideo key={original?.id ?? event.id} event={event} rule={rule} offer={accepted} original={original ?? undefined} used={limit.used} />}
      </div>
    </div>
    {clips.length > 0 && <section className="stack" style={{ marginTop: 26 }}>
      <h2>Clips from the event you can post</h2>
      <ClipGroups clips={clips} extra={clip => <SharePanel clipId={clip.id} compact />} />
    </section>}
  </>;
}

/** Shown instead of the form: another video would pass the check but never be paid. */
function LimitReached({ event, limit: { waiting, offerDone }, others }: { event: Campaign; limit: ReturnType<typeof videosLeft>; others: Rule[] }) {
  const max = event.maxVideosPerInfluencer, kind = event.extraRules?.length ? "for this kind of video" : "in this event";
  return <section className="panel stack">
    <h2>{offerDone ? "Your offer is completed and paid" : waiting.length ? "Your video is sent" : "You’ve reached the limit"}</h2>
    <p>{offerDone ? `You’ve made every video the offer asked for, so you can’t send more ${kind}.`
      : `${event.orgName} pays each creator for ${max === 1 ? "1 video" : `up to ${max} videos`} ${kind}, and you’ve already sent ${max === 1 ? "yours" : "them"}.`}
      {!offerDone && waiting.length > 0 && " If it isn’t approved, you can send another one."}</p>
    {others.length > 0 && <p>You can still make: <strong>{others.map(rule => rule.name).join(", ")}</strong>. Choose it in the brief.</p>}
    {waiting.length ? <Link className="text-button" href={`/influencer/videos/${waiting[0].id}`}>View video status</Link>
      : <Link className="text-button" href="/influencer/wallet">View payout</Link>}
  </section>;
}

function SendVideo({ event, rule: { id: ruleId, name, rules }, offer, original, used }: { event: Campaign; rule: Rule; offer?: BlindOffer; original?: Submission; used: number }) {
  const router = useRouter();
  const { influencer } = useAccount();
  const [video, setVideo] = useState<File>();
  const [duration, setDuration] = useState<number>();
  const [caption, setCaption] = useState(original?.caption ?? "");
  const { busy, message, run } = useAction();
  const hints = captionHints(caption, rules);
  const missing = hints.some(hint => !hint.done);
  const fixed = captionWithRequirements(caption, rules);
  const { minDurationSec, maxDurationSec } = rules;
  useEffect(() => {
    if (!video) return;
    let active = true;
    videoLength(video).then(value => { if (active) setDuration(value); }, () => { if (active) setDuration(NaN); });
    return () => { active = false; };
  }, [video]);
  const problem = duration === undefined ? "" : !Number.isFinite(duration) || (video?.type !== "video/mp4" && !video?.name.toLowerCase().endsWith(".mp4"))
    ? "Choose a playable MP4 file." : duration < minDurationSec || duration > maxDurationSec
      ? `This video is ${duration.toFixed(1)} seconds. Choose a video between ${minDurationSec} and ${maxDurationSec} seconds.` : "";
  const ready = !busy && !missing && !!caption.trim() && duration !== undefined && !problem;
  function submit(change: FormEvent<HTMLFormElement>) {
    change.preventDefault();
    const postUrl = String(new FormData(change.currentTarget).get("postUrl")).trim();
    if (ready && video && influencer) run(async () => {
      const sent = await api.submit(video, {
        campaignId: event.id, platform: influencer.platform, caption: caption.trim(), ...(postUrl && { postUrl }), ...(offer && { offerId: offer.id }), ...(ruleId && { ruleId }),
      });
      router.push(`/influencer/videos/${sent.id}`);
    });
  }
  if (event.status === "CLOSED") return <section className="panel empty"><p>This event has ended and takes no new videos.</p></section>;
  return <form className="panel stack" onSubmit={submit}>
    <div><h2>{original ? "Fix and resubmit" : "Send your video"}</h2>
      {influencer && <p className="muted">{event.extraRules?.length ? `${name} · ` : ""}For {PLATFORM[influencer.platform]}, as {influencer.handle}</p>}
      {offer ? <p className="muted">Using your accepted offer: {offer.videoCount ?? 1} {(offer.videoCount ?? 1) === 1 ? "video" : "videos"}, {eur(offer.offeredPayoutEur)} each.</p>
        : <p>{event.orgName} pays each creator for <strong>{event.maxVideosPerInfluencer === 1 ? "1 video" : `up to ${event.maxVideosPerInfluencer} videos`}</strong> {event.extraRules?.length ? "of this kind" : "in this event"}{used > 0 && `, and you’ve sent ${used}`}.</p>}
      {original && <p>We kept your caption. Choose the corrected video below.</p>}
    </div>
    <VideoPicker label="Video" hint={`MP4, ${minDurationSec}–${maxDurationSec} seconds`} file={video} onPick={file => { setVideo(file); setDuration(undefined); }} />
    {problem && <p className="error" role="alert">{problem}</p>}
    {video && duration === undefined && <p role="status">Checking video length…</p>}
    <label>Caption<textarea rows={3} value={caption} onChange={change => setCaption(change.target.value)} maxLength={2200} required placeholder="The caption you’ll post with the video" /></label>
    {hints.length > 0 && <div className="chips" aria-label="Caption needs">{hints.map(hint => <span key={hint.label} className={hint.done ? "chip done" : "chip"}>
      {hint.done ? <CheckCircle size={15} weight="fill" aria-label="Done:" /> : <Circle size={15} aria-label="Missing:" />}{hint.label}</span>)}</div>}
    {missing && (fixed.length > 2200
      ? <p className="error">Shorten the caption by {fixed.length - 2200} characters to fit the required tags.</p>
      : <button type="button" className="text-button" onClick={() => setCaption(fixed)}>Add missing tags</button>)}
    <label><span>Link to the post <small>{rules.minViews ? "needed to count views" : "optional"}</small></span><input type="url" name="postUrl" placeholder="https://www.tiktok.com/@you/video/…" /></label>
    {message && <p className="error" role="alert">{message}</p>}
    <button className="button primary" disabled={!ready}>{busy ? "Sending…" : "Send for checking"}</button>
  </form>;
}

function OfferCard({ offer, event, videos, onChange }: { offer: BlindOffer; event?: Campaign; videos: Submission[]; onChange: () => void }) {
  const { busy, message, run } = useAction();
  const answer = (choice: "accept" | "decline") => run(async () => { await api.answerOffer(offer.id, choice); onChange(); });
  const href = `/influencer/events/${offer.campaignId}`;
  const done = complete(offer);
  const closed = event?.status === "CLOSED";
  const checking = inProgress(offer, videos);
  const rejected = videos.find(v => v.offerId === offer.id && v.status === "REJECTED");
  const pending = offer.status === "PENDING" && !closed;
  const accepted = offer.status === "ACCEPTED";
  const total = offer.videoCount ?? 1;
  return <section className="panel stack offer-card">
    <div><h2>{event ? event.title : "You have an offer"}</h2><p className="muted">{event ? `${event.orgName} · ` : ""}{moment(offer.createdAt)}</p></div>
    <Badge tone={done ? "good" : pending ? "wait" : "muted"}>
      {done ? "Completed · Paid" : offer.status === "DECLINED" ? "Declined" : offer.status === "WITHDRAWN" ? "Withdrawn by the brand"
        : closed ? "Event ended" : pending ? "Awaiting your reply" : checking ? submissionState(checking, "INFLUENCER").label : "Accepted"}
    </Badge>
    <PayDetails gross={offer.offeredPayoutEur} />
    {event && event.extraRules?.length ? <p><strong>{ruleOf(event, offer.ruleId).name}</strong></p> : null}
    {total > 1 && <p>{offer.videosPaid ?? 0} of {total} videos paid</p>}
    <p className="prose">{offer.message}</p>
    <div className="row">
      {pending && <>
        {event && <Link className="text-button" href={href}>View brief</Link>}
        <button className="button primary" disabled={busy} onClick={() => answer("accept")}>Accept</button>
        <button className="button" disabled={busy} onClick={() => answer("decline")}>Decline</button>
      </>}
      {accepted && (done ? <Link className="text-button" href="/influencer/wallet">View payout</Link>
        : checking ? <Link className="text-button" href={`/influencer/videos/${checking.id}`}>View video status</Link>
        : !closed && (rejected ? <Link className="button primary" href={href + "?retry=" + encodeURIComponent(rejected.id)}>Fix and resubmit</Link>
          : <Link className="button primary" href={href}>Send the video</Link>))}
    </div>
    {message && <p className="error" role="alert">{message}</p>}
  </section>;
}

export function Offers() {
  const { data, error, reload } = useLoad(async () => {
    const [offers, videos] = await Promise.all([api.offers(), api.mySubmissions()]);
    const ids = [...new Set(offers.map(offer => offer.campaignId))];
    const events = new Map((await Promise.all(ids.map(id => api.campaign(id)))).map(event => [event.id, event]));
    const priority = (offer: BlindOffer) => events.get(offer.campaignId)?.status !== "OPEN" || complete(offer) ? 2
      : offer.status === "PENDING" ? 0 : offer.status === "ACCEPTED" ? 1 : 2;
    offers.sort((a, b) => priority(a) - priority(b) || b.createdAt.localeCompare(a.createdAt));
    return { offers, events, videos };
  }, "offers", 4000);
  return <>
    <div className="page-header"><div><h1>Offers</h1><p>Brands that picked you for a video.</p></div></div>
    {!data ? <Waiting error={error} retry={reload} /> : data.offers.length
      ? <div className="cards">{data.offers.map(offer => <OfferCard key={offer.id} offer={offer} videos={data.videos} event={data.events.get(offer.campaignId)} onChange={reload} />)}</div>
      : <div className="panel empty"><p>No offers yet. You can still send a video to any open event.</p><Link className="button primary" href="/influencer">See events</Link></div>}
  </>;
}

export function MyVideos() {
  const { data: rows, error, reload } = useLoad(async () => {
    const videos = await api.mySubmissions();
    const ids = [...new Set(videos.map(video => video.campaignId))];
    const events = new Map((await Promise.all(ids.map(id => api.campaign(id)))).map(event => [event.id, event]));
    return videos.map(submission => ({ submission, event: events.get(submission.campaignId)! }));
  }, "videos", 4000);
  return <>
    <div className="page-header"><div><h1>My videos</h1></div></div>
    {!rows ? <Waiting error={error} retry={reload} /> : rows.length ? <section className="panel"><ul className="list">{rows.map(({ submission, event }) => {
      const { label, tone } = submissionState(submission, "INFLUENCER");
      return <li key={submission.id}>
        <Link className="main" href={`/influencer/videos/${submission.id}`}><strong>{event.title}</strong> <span className="muted">{moment(submission.submittedAt)}</span><span className="muted clamp">{submission.caption}</span></Link>
        <Badge tone={tone}>{label}</Badge>
      </li>;
    })}</ul></section> : <div className="panel empty"><p>Videos you send show up here.</p><Link className="button primary" href="/influencer">See events</Link></div>}
  </>;
}
