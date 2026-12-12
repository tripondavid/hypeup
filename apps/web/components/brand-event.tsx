"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Check } from "@phosphor-icons/react";
import type { BlindOffer, Campaign, Influencer, Submission, SuggestedInfluencer, VerifiedAccount } from "@contracts/types";
import { api } from "@/lib/api";
import { ApiError } from "@/lib/errors";
import { cents, count, day, eur, moment, percent, PLATFORM, submissionState } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { describeRules } from "@/lib/rules";
import { ChangeCover } from "./event-list";
import { TopUpDialog } from "./top-up";
import { ClipsTab } from "./clips";
import { RecheckViews } from "./scorecard";
import { Avatar, Back, Badge, Dialog, EventLogo, Ledger, Video, Waiting } from "./ui";

const TABS = [["videos", "Videos"], ["influencers", "Influencers"], ["clips", "Clips"], ["brief", "Brief"]] as const;
const freeBudget = (event: Campaign) => cents(event.escrowRemainingEur - event.committedEur);

export function BrandEvent({ id }: { id: string }) {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const tab = params.get("tab") ?? "videos";
  const [toppingUp, setToppingUp] = useState(false);
  const { data, error, reload } = useLoad(async () => {
    const [event, submissions, ledger, influencers] = await Promise.all([api.campaign(id), api.submissions(id), api.ledger(id), api.influencers()]);
    return { event, submissions, ledger, influencers };
  }, id, 2500);
  if (!data) return <Waiting error={error} retry={reload} />;
  const { event, submissions, ledger } = data;
  const names = new Map(data.influencers.map(row => [row.id, row.handle]));
  const unpaid = submissions.filter(row => row.payoutStatus === "AWAITING_BUDGET");
  const missing = Math.max(0, cents(unpaid.reduce((sum, row) => sum + (row.offerId ? 0 : event.payoutPerVideoEur), 0) - freeBudget(event)));

  return <>
    <Back href="/brand">All events</Back>
    <div className="page-header">
      <div className="row" style={{ flexWrap: "nowrap" }}>
        <EventLogo event={event} />
        <div><h1>{event.title}</h1><p>{event.status === "OPEN" ? `Open until ${day(event.endsAt)}` : "Ended"} · {event.maxVideos} {event.maxVideos === 1 ? "video" : "videos"} × {eur(event.payoutPerVideoEur)}</p></div>
      </div>
      <div className="row"><ChangeCover event={event} />
        {event.status === "OPEN" && <button className="button" onClick={() => setToppingUp(true)}>Top up budget</button>}
      </div>
    </div>
    <div className="stack">
      {params.get("created") === "1" && tab === "influencers" && event.status === "OPEN" &&
        <div className="event-success row" role="status"><Check weight="bold" size={22} aria-hidden />
          <div><h2>Your event is live</h2><p>Invite a creator below. Each offer reserves its price from your budget.</p></div>
        </div>}
      {error && <p className="error" role="status">{error}</p>}
      {unpaid.length > 0 && <div className="notice" role="status">
        <span><strong>{unpaid.length === 1 ? "A video passed but the budget is used up" : `${unpaid.length} videos passed but the budget is used up`}</strong>Top up to pay {unpaid.length === 1 ? "it" : "them"}.</span>
        {event.status === "OPEN" && <button className="button primary" onClick={() => setToppingUp(true)}>Top up</button>}
      </div>}
      {tab !== "clips" && <HeldFunds event={event} />}
      <div className="tabs" role="group" aria-label="Event sections">{TABS.map(([key, label]) => <button key={key} aria-pressed={tab === key}
        onClick={() => router.replace(`${path}?tab=${key}`, { scroll: false })}>{label}</button>)}</div>
      {tab === "videos" && <div className="split">
        <Videos event={event} rows={submissions} names={names} onChange={reload} />
        <section className="panel stack"><h2>Transactions</h2><Ledger rows={ledger} names={names} viewer="BRAND" /></section>
      </div>}
      {tab === "influencers" && <Influencers event={event} onChange={reload} />}
      {tab === "clips" && <ClipsTab event={event} />}
      {tab === "brief" && <section className="panel stack"><h2>What influencers see</h2><p className="prose">{event.description}</p><Rules event={event} /></section>}
    </div>
    {toppingUp && <TopUpDialog event={event} amount={missing || event.payoutPerVideoEur} onClose={() => setToppingUp(false)} onDone={reload} />}
  </>;
}

export const Rules = ({ event }: { event: Campaign }) => <ul className="rules">
  {describeRules(event.rules).map(rule => <li key={rule}><Check size={15} weight="bold" aria-hidden />{rule}</li>)}
</ul>;

function HeldFunds({ event }: { event: Campaign }) {
  const free = freeBudget(event), paid = cents(event.budgetEur - event.escrowRemainingEur);
  const parts = [["paid", "Paid out", paid], ["promised", "Promised in offers", event.committedEur], ["free", "Free", free]] as const;
  return <section className="panel held">
    <div className="figure" aria-live="polite"><strong>{eur(event.escrowRemainingEur)}</strong><span>held for payouts, of {eur(event.budgetEur)}</span></div>
    <div className="bar" aria-hidden>{parts.filter(([, , amount]) => amount > 0).map(([kind, , amount]) => <span key={kind} className={kind} style={{ flexGrow: amount, flexBasis: 0 }} />)}</div>
    <div className="keys">{parts.map(([kind, label, amount]) => <span key={kind} className={`key ${kind}`}>{label} <strong>{eur(amount)}</strong></span>)}</div>
  </section>;
}

function Videos({ event, rows, names, onChange }: { event: Campaign; rows: Submission[]; names: Map<string, string>; onChange: () => void }) {
  return <section className="panel stack">
    <h2>Videos from influencers</h2>
    {rows.length ? <ul className="list">{[...rows].sort((a, b) => b.submittedAt.localeCompare(a.submittedAt)).map(row => {
      const { label, tone } = submissionState(row, "BRAND");
      return <li key={row.id}>
        <Link className="main" href={`/brand/events/${event.id}/videos/${row.id}`}>
          <strong>{names.get(row.influencerId) ?? "Influencer"}</strong> <span className="muted">{PLATFORM[row.platform]} · {moment(row.submittedAt)}</span>
          <span className="muted clamp">{row.caption}</span>
          {row.status === "AWAITING_METRICS" && row.metricsDeadline && <span className="muted">Checked again until {moment(row.metricsDeadline)}</span>}
        </Link>
        <span className="row">
          {row.status === "AWAITING_METRICS" && <RecheckViews id={row.id} onDone={onChange} />}
          <Badge tone={tone}>{label}</Badge>
        </span>
      </li>;
    })}</ul> : <div className="empty"><p>No videos yet. Invite influencers to get the first one.</p>
      <Link className="button primary" href={`/brand/events/${event.id}?tab=influencers`}>See suggested influencers</Link></div>}
  </section>;
}

const OFFER = { PENDING: ["wait", "Waiting for an answer"], ACCEPTED: ["good", "Accepted"], DECLINED: ["muted", "Declined"], WITHDRAWN: ["muted", "Withdrawn"] } as const;

function Influencers({ event, onChange }: { event: Campaign; onChange: () => void }) {
  const [chosen, setChosen] = useState<Influencer>();
  const { data: people, error, reload } = useLoad(() => api.suggestedInfluencers(event.id), event.id);
  const { data: offers = [], reload: reloadOffers } = useLoad(() => api.offers(event.id), event.id, 2500);
  if (!people) return <Waiting error={error} retry={reload} what="Finding influencers who fit…" />;
  return <section className="panel stack">
    <h2>Suggested for this event</h2>
    {people.length ? <ul className="list">{people.map(row => <Person key={row.influencer.id} row={row} event={event}
      offer={offers.find(offer => offer.influencerId === row.influencer.id)} onOffer={() => setChosen(row.influencer)} onChange={() => { reloadOffers(); onChange(); }} />)}</ul>
      : <div className="empty"><p>No influencer shares this event’s tags yet.</p></div>}
    {chosen && <OfferDialog event={event} influencer={chosen} onClose={() => setChosen(undefined)} onChange={() => { reloadOffers(); onChange(); }} />}
  </section>;
}

/** Accounts the creator connected with TikTok or YouTube sign-in: handle and audience come from the platform. */
function Verified({ accounts }: { accounts?: VerifiedAccount[] }) {
  if (!accounts?.length) return null;
  return <span className="row">{accounts.map(account => <Badge key={account.platform} tone="good">
    ✓ Verified {account.platform === "TIKTOK" ? "TikTok" : "YouTube"} {account.handle}
    {account.audience != null && ` · ${count(account.audience)} ${account.platform === "TIKTOK" ? "followers" : "subscribers"}`}
  </Badge>)}</span>;
}

function Person({ row: { influencer, reasons, score, verified }, event, offer, onOffer, onChange }: {
  row: SuggestedInfluencer; event: Campaign; offer?: BlindOffer; onOffer: () => void; onChange: () => void;
}) {
  const { busy, message, run } = useAction();
  const [profile, setProfile] = useState(false);
  return <li>
    <Avatar influencer={influencer} />
    <div className="main">
      <button className="text-button" onClick={() => setProfile(true)}>{influencer.handle} · View profile</button> <span className="muted">{PLATFORM[influencer.platform]} · {count(influencer.followers)} followers · {count(influencer.avgViews)} views on average</span>
      {verified?.length ? <div style={{ marginTop: 6 }}><Verified accounts={verified} /></div> : null}
      <div className="chips" style={{ marginTop: 6 }}>{reasons.map(reason => <span className="chip" key={reason}>{reason}</span>)}</div>
    </div>
    <span className="row">
      <span className="muted">{Math.round(score * 100)}% match</span>
      {offer && <Badge tone={OFFER[offer.status][0]}>{OFFER[offer.status][1]} · {eur(offer.offeredPayoutEur)}</Badge>}
      {offer?.status === "PENDING" && <button className="button" disabled={busy} onClick={() => run(async () => { await api.withdrawOffer(offer.id); onChange(); })}>{busy ? "Withdrawing…" : "Withdraw"}</button>}
      {(!offer || offer.status === "DECLINED" || offer.status === "WITHDRAWN") && event.status === "OPEN" && <button className="button" onClick={onOffer}>Send offer</button>}
      {message && <span className="error" role="alert">{message}</span>}
    </span>
    {profile && <CreatorProfile person={influencer} verified={verified} onClose={() => setProfile(false)} />}
  </li>;
}

function CreatorProfile({ person, verified, onClose }: { person: Influencer; verified?: VerifiedAccount[]; onClose: () => void }) {
  const { data, error, reload } = useLoad(async () => {
    const events = await api.campaigns(true);
    const results = await Promise.allSettled(events.map(event => api.submissions(event.id)));
    const videos = results.flatMap(result => result.status === "fulfilled" ? result.value : [])
      .filter(video => video.influencerId === person.id)
      .sort((a, b) => b.submittedAt.localeCompare(a.submittedAt)).slice(0, 3);
    return { videos, partial: results.some(result => result.status === "rejected") };
  }, person.id);
  return <Dialog title={person.handle} onClose={onClose}>
    <div className="row creator-profile"><Avatar influencer={person} />
      <div><strong>{PLATFORM[person.platform]} · {person.zone}</strong><p className="muted">{person.tags.join(" · ")}</p></div>
    </div>
    {verified?.length ? <Verified accounts={verified} /> : <p className="muted">No connected TikTok or YouTube account yet: these numbers are from the creator’s profile.</p>}
    <dl className="figures">
      <div className="figure"><strong>{count(person.followers)}</strong><span>followers</span></div>
      <div className="figure"><strong>{count(person.avgViews)}</strong><span>avg. views</span></div>
      <div className="figure"><strong>{percent(person.engagementRatio)}</strong><span>engagement</span></div>
    </dl>
    <h3>Recent videos for your brand</h3>
    {!data ? <Waiting error={error} retry={reload} /> : <>
      {data.partial && <p className="muted">Some events couldn’t load. <button className="text-button" onClick={reload}>Try again</button></p>}
      {!data.partial && !data.videos.length && <p className="muted">No videos sent to your events yet.</p>}
      {data.videos.map(video => <div key={video.id} className="stack tight">
        <Video url={video.videoUrl} label={video.caption || "Submitted video"} />
        <Link className="text-button clamp" href={`/brand/events/${video.campaignId}/videos/${video.id}`}>{video.caption || "View scorecard"}</Link>
      </div>)}
    </>}
    <button className="button" onClick={onClose}>Close</button>
  </Dialog>;
}

function OfferDialog({ event, influencer, onClose, onChange }: { event: Campaign; influencer: Influencer; onClose: () => void; onChange: () => void }) {
  const [price, setPrice] = useState(event.payoutPerVideoEur);
  const { busy, error, message, run, clear } = useAction();
  const short = error instanceof ApiError && error.code === "BUDGET_EXHAUSTED"
    ? { free: Number(error.details.freeEur ?? 0), needed: Number(error.details.neededEur ?? price) } : null;
  const [text, setText] = useState(`Hi ${influencer.handle}! We’d love a video from you at ${event.title}.`);
  const send = () => run(async () => {
    await api.sendOffer({ campaignId: event.id, influencerId: influencer.id, offeredPayoutEur: cents(price), message: text.trim() });
    onChange();
    onClose();
  });
  const gap = short && cents(short.needed - short.free);
  return <Dialog title={`Offer for ${influencer.handle}`} onClose={onClose}>
    <form className="stack" onSubmit={submit => { submit.preventDefault(); send(); }}>
      <label>Price for the video, €<input type="number" min={1} step="0.01" value={price || ""} onChange={change => { setPrice(change.target.valueAsNumber); clear(); }} required autoFocus />
        <small>{eur(freeBudget(event))} of the budget is free. The price is set aside until the video is paid, or the offer is declined or withdrawn.</small></label>
      <label>Message<textarea rows={3} value={text} onChange={change => setText(change.target.value)} maxLength={1000} required /></label>
      {short && gap ? <div className="notice" role="alert">
        <span><strong>Budget used up</strong>{eur(short.free)} left, this needs {eur(short.needed)}.</span>
        <button type="button" className="button primary" disabled={busy} onClick={() => run(async () => { await api.topUp(event.id, gap); onChange(); })}>Top up {eur(gap)}</button>
      </div> : message && <p className="error" role="alert">{message}</p>}
      <div className="row">
        <button className="button primary" disabled={busy || !!short}>{busy ? "One moment…" : "Send offer"}</button>
        <button type="button" className="button" onClick={onClose}>Cancel</button>
      </div>
      {short && <p className="muted">Top up, or enter a lower price above.</p>}
    </form>
  </Dialog>;
}
