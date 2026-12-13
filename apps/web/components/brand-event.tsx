"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Check } from "@phosphor-icons/react";
import type { BlindOffer, Campaign, CampaignRules, Influencer, Submission, SuggestedInfluencer, VerifiedAccount } from "@contracts/types";
import { api } from "@/lib/api";
import { ApiError } from "@/lib/errors";
import { eventRules, freeMoney, ruleOf } from "@/lib/event-rules";
import { cents, count, day, eur, moment, percent, PLATFORM, submissionState } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { offerTip } from "@/lib/price-tips";
import { draftTopics } from "@/lib/dot";
import { Dot, EventDot } from "./dot";
import { describeRules } from "@/lib/rules";
import { ChangeCover, EventCover } from "./event-list";
import { TopUpDialog } from "./top-up";
import { ClipsTab } from "./clips";
import { PriceHint, usePriceGuide } from "./price-tip";
import { draftBudget, MAX_RULES, newDraft, RuleChecks, RuleMoney, RuleName, toRule } from "./rule-editor";
import { RecheckViews } from "./scorecard";
import { Avatar, Back, Badge, Dialog, EventLogo, Ledger, Video, Waiting, useMedia } from "./ui";
import { VerifiedMark, VerifiedStats } from "./verified";

const TABS = [["videos", "Videos"], ["influencers", "Influencers"], ["clips", "Clips"], ["brief", "Brief"]] as const;

export function BrandEvent({ id }: { id: string }) {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const tab = params.get("tab") ?? "videos";
  const [toppingUp, setToppingUp] = useState(false);
  const [addingRule, setAddingRule] = useState(false);
  const { data, error, reload } = useLoad(async () => {
    const [event, submissions, ledger, influencers] = await Promise.all([api.campaign(id), api.submissions(id), api.ledger(id), api.influencers()]);
    return { event, submissions, ledger, influencers };
  }, id, 2500);
  if (!data) return <Waiting error={error} retry={reload} />;
  const { event, submissions, ledger } = data;
  const names = new Map(data.influencers.map(row => [row.id, row.handle]));
  const unpaid = submissions.filter(row => row.payoutStatus === "AWAITING_BUDGET");
  const rules = eventRules(event);
  // The first rule with a video waiting for money, and how much it lacks. Each rule pays only from its own budget.
  const short = rules.find(rule => unpaid.some(row => ruleOf(event, row.ruleId).id === rule.id));
  const missing = short ? Math.max(0, cents(unpaid.filter(row => !row.offerId && ruleOf(event, row.ruleId).id === short.id).length * short.payoutPerVideoEur - freeMoney(short))) : 0;
  const total = rules.reduce((sum, rule) => sum + rule.maxVideos, 0);

  return <>
    <Back href="/brand">All events</Back>
    <EventCover event={event} className="event-banner" eager />
    <div className="page-header">
      <div className="row" style={{ flexWrap: "nowrap" }}>
        <EventLogo event={event} />
        <div><h1>{event.title}</h1><p>{event.status === "OPEN" ? `Open until ${day(event.endsAt)}` : "Ended"} · {total} {total === 1 ? "video" : "videos"} {rules.length > 1 ? `in ${rules.length} rules` : `× ${eur(event.payoutPerVideoEur)}`}</p></div>
      </div>
      <div className="row"><ChangeCover event={event} onDone={reload} />
        {event.status === "OPEN" && rules.length < MAX_RULES && <button className="button" onClick={() => setAddingRule(true)}>Add a rule</button>}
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
        <span><strong>{unpaid.length === 1 ? "A video passed" : `${unpaid.length} videos passed`} but the budget {rules.length > 1 && short ? `of “${short.name}” ` : ""}is used up</strong>Top up to pay {unpaid.length === 1 ? "it" : "them"}.</span>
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
      {tab === "brief" && <section className="panel stack"><h2>What influencers see</h2><p className="prose">{event.description}</p>
        {rules.length > 1 ? rules.map(rule => <div key={rule.id ?? ""} className="stack tight"><h3>{rule.name} · {eur(rule.payoutPerVideoEur)} per video</h3><Rules rules={rule.rules} /></div>) : <Rules event={event} />}</section>}
    </div>
    {toppingUp && <TopUpDialog event={event} amount={missing || undefined} ruleId={short?.id} onClose={() => setToppingUp(false)} onDone={reload} />}
    {addingRule && <AddRuleDialog event={event} onClose={() => setAddingRule(false)} onDone={reload} />}
    {tab !== "clips" && <EventDot campaigns={[event]} videos={submissions} />}
  </>;
}

/** The checks of an event's first rule, or the given ones. */
export const Rules = ({ event, rules = event?.rules }: { event?: Campaign; rules?: CampaignRules }) => <ul className="rules">
  {(rules ? describeRules(rules) : []).map(rule => <li key={rule}><Check size={15} weight="bold" aria-hidden />{rule}</li>)}
</ul>;

function HeldFunds({ event }: { event: Campaign }) {
  const rules = eventRules(event);
  const free = freeMoney(event), paid = cents(event.budgetEur - event.escrowRemainingEur);
  const parts = [["paid", "Paid out", paid], ["promised", "Promised in offers", event.committedEur], ["free", "Free", free]] as const;
  return <section className="panel held">
    <div className="figure" aria-live="polite"><strong>{eur(event.escrowRemainingEur)}</strong><span>held for payouts, of {eur(event.budgetEur)}</span></div>
    <div className="bar" aria-hidden>{parts.filter(([, , amount]) => amount > 0).map(([kind, , amount]) => <span key={kind} className={kind} style={{ flexGrow: amount, flexBasis: 0 }} />)}</div>
    <div className="keys">{parts.map(([kind, label, amount]) => <span key={kind} className={`key ${kind}`}>{label} <strong>{eur(amount)}</strong></span>)}</div>
    {rules.length > 1 && <ul className="rule-budgets">{rules.map(rule => <li key={rule.id ?? ""}>
      <span>{rule.name} <span className="muted">{rule.maxVideos} × {eur(rule.payoutPerVideoEur)}</span></span>
      <span><strong>{eur(rule.escrowRemainingEur)}</strong> <span className="muted">of {eur(rule.budgetEur)}</span></span>
    </li>)}</ul>}
  </section>;
}

function Videos({ event, rows, names, onChange }: { event: Campaign; rows: Submission[]; names: Map<string, string>; onChange: () => void }) {
  return <section className="panel stack">
    <h2>Videos from influencers</h2>
    {rows.length ? <ul className="list">{[...rows].sort((a, b) => b.submittedAt.localeCompare(a.submittedAt)).map(row => {
      const { label, tone } = submissionState(row, "BRAND");
      return <li key={row.id}>
        <Link className="main" href={`/brand/events/${event.id}/videos/${row.id}`}>
          <strong>{names.get(row.influencerId) ?? "Influencer"}</strong> <span className="muted">{PLATFORM[row.platform]} · {moment(row.submittedAt)}{eventRules(event).length > 1 && ` · ${ruleOf(event, row.ruleId).name}`}</span>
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

function Person({ row: { influencer, reasons, score, verified }, event, offer, onOffer, onChange }: {
  row: SuggestedInfluencer; event: Campaign; offer?: BlindOffer; onOffer: () => void; onChange: () => void;
}) {
  const { busy, message, run } = useAction();
  const [profile, setProfile] = useState(false);
  return <li>
    <Avatar influencer={influencer} />
    <div className="main">
      <button className="text-button" onClick={() => setProfile(true)}>{influencer.handle}</button><VerifiedMark accounts={verified} />
      {" "}<span className="muted">{[PLATFORM[influencer.platform], `${count(influencer.followers)} followers`,
        influencer.avgViews ? `${count(influencer.avgViews)} avg. views` : ""].filter(Boolean).join(" · ")}</span>
      {verified?.length ? <div style={{ marginTop: 4 }}><VerifiedStats accounts={verified} /></div> : null}
      {score > 0 && <div className="chips" style={{ marginTop: 6 }}>{reasons.map(reason => <span className="chip" key={reason}>{reason}</span>)}</div>}
    </div>
    <span className="row">
      {score > 0 ? <span className="muted">{Math.round(score * 100)}% match</span> : <span className="new-creator">New creator</span>}
      {offer && <Badge tone={OFFER[offer.status][0]}>{OFFER[offer.status][1]} · {eur(offer.offeredPayoutEur)}{eventRules(event).length > 1 && ` · ${ruleOf(event, offer.ruleId).name}`}</Badge>}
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
    {verified?.length
      ? <p className="row">Verified accounts <VerifiedMark accounts={verified} /> <VerifiedStats accounts={verified} /></p>
      : <p className="muted">No verified TikTok or YouTube account yet. The numbers below are self-reported.</p>}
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
  const rules = eventRules(event);
  const [ruleId, setRuleId] = useState<string>();
  const [price, setPrice] = useState(event.payoutPerVideoEur);
  const guide = usePriceGuide(event.tags);
  const { busy, error, message, run, clear } = useAction();
  const short = error instanceof ApiError && error.code === "BUDGET_EXHAUSTED"
    ? { free: Number(error.details.freeEur ?? 0), needed: Number(error.details.neededEur ?? price) } : null;
  const [text, setText] = useState(`Hi ${influencer.handle}! We’d love a video from you at ${event.title}.`);
  const send = () => run(async () => {
    await api.sendOffer({ campaignId: event.id, influencerId: influencer.id, offeredPayoutEur: cents(price), message: text.trim(), ...(ruleId && { ruleId }) });
    onChange();
    onClose();
  });
  const gap = short && cents(short.needed - short.free);
  const draft = { price, videos: 1, followers: influencer.followers, free: freeMoney(ruleOf(event, ruleId)) };
  return <Dialog title={`Offer for ${influencer.handle}`} onClose={onClose}>
    <form className="stack" onSubmit={submit => { submit.preventDefault(); send(); }}>
      {rules.length > 1 && <label>Rule<select value={ruleId ?? ""} onChange={change => {
        const id = change.target.value || undefined;
        setRuleId(id); setPrice(ruleOf(event, id).payoutPerVideoEur); clear();
      }}>{rules.map(rule => <option key={rule.id ?? ""} value={rule.id ?? ""}>{rule.name} · {eur(rule.payoutPerVideoEur)}</option>)}</select></label>}
      <label>Price for the video, €<input type="number" min={1} step="0.01" value={price || ""} onChange={change => { setPrice(change.target.valueAsNumber); clear(); }} required autoFocus />
        <small>{eur(freeMoney(ruleOf(event, ruleId)))} of {rules.length > 1 ? "this rule’s" : "the"} budget is free. The price is set aside until the video is paid, or the offer is declined or withdrawn.</small></label>
      <Dot inline topics={draftTopics(guide, draft)} draft={draft} guide={guide}
        scope={{ campaignId: event.id, tags: guide?.niche ? [guide.niche] : event.tags, followers: influencer.followers }} />
      <PriceHint price={price} tipFor={value => {
        const tip = offerTip(guide, influencer.followers, value);
        return tip?.source ? tip : undefined;
      }} />
      <label>Message<textarea rows={3} value={text} onChange={change => setText(change.target.value)} maxLength={1000} required /></label>
      {short && gap ? <div className="notice" role="alert">
        <span><strong>Budget used up</strong>{eur(short.free)} left, this needs {eur(short.needed)}.</span>
        <button type="button" className="button primary" disabled={busy} onClick={() => run(async () => { await api.topUp(event.id, gap, undefined, ruleId); onChange(); })}>Top up {eur(gap)}</button>
      </div> : message && <p className="error" role="alert">{message}</p>}
      <div className="row">
        <button className="button primary" disabled={busy || !!short}>{busy ? "One moment…" : "Send offer"}</button>
        <button type="button" className="button" onClick={onClose}>Cancel</button>
      </div>
      {short && <p className="muted">Top up, or enter a lower price above.</p>}
    </form>
  </Dialog>;
}

function AddRuleDialog({ event, onClose, onDone }: { event: Campaign; onClose: () => void; onDone: () => void }) {
  const brand = event.rules.targetBrandName;
  const [draft, setDraft] = useState(() => newDraft(0, brand.replace(/\s+/g, "")));
  const logo = useMedia(event.logoUrl);
  const { busy, message, run } = useAction();
  return <Dialog title="Add a rule" onClose={onClose}>
    <form className="stack" onSubmit={submit => {
      submit.preventDefault();
      run(async () => { await api.addRule(event.id, toRule(draft, brand)); onDone(); onClose(); });
    }}>
      <p className="muted">For another kind of video, with its own checks and budget. Influencers choose which one to film.</p>
      <RuleName draft={draft} onChange={setDraft} />
      <RuleMoney draft={draft} onChange={setDraft} />
      <RuleChecks draft={draft} onChange={setDraft} logo={logo} />
      {message && <p className="error" role="alert">{message}</p>}
      <div className="row">
        <button className="button primary" disabled={busy}>{busy ? "Adding…" : `Add rule and hold ${eur(draftBudget(draft))}`}</button>
        <button type="button" className="button" onClick={onClose}>Cancel</button>
      </div>
    </form>
  </Dialog>;
}
