"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, FilmStrip, Plus, Wallet } from "@phosphor-icons/react";
import type { Campaign, Submission } from "@contracts/types";
import { api, isMock } from "@/lib/api";
import { cents, count, eur, moment, percent, PLATFORM } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { EventList } from "./event-list";
import { Dot, EventDot } from "./dot";
import { Waiting } from "./ui";

export function BrandEvents() {
  const { data: events, error, reload } = useLoad(() => api.campaigns(true), "events", 4000);
  return <>
    <div className="page-header">
      <h1>Your events</h1>
      <Link className="button primary" href="/brand/events/new"><Plus size={18} aria-hidden /> New event</Link>
    </div>
    {!events ? <Waiting error={error} retry={reload} /> : events.length ? <>
      <Overview events={events} />
    </> : <div className="panel empty">
      <p>Create your first event to start getting videos.</p>
      <Link className="button primary" href="/brand/events/new">New event</Link>
    </div>}
    {events?.length === 0 && <Dot />}
  </>;
}

function Overview({ events }: { events: Campaign[] }) {
  const open = events.filter(event => event.status === "OPEN");
  const sum = (pick: (event: Campaign) => number) => cents(open.reduce((total, event) => total + pick(event), 0));
  const held = sum(event => event.escrowRemainingEur);
  const promised = sum(event => event.committedEur);
  // Only open events still hold funds. A closed event's balance can include refunds.
  const paid = sum(event => event.budgetEur - event.escrowRemainingEur);
  const { data, error, reload } = useLoad(async () => {
    const batches = await Promise.allSettled(events.map(event => api.submissions(event.id)));
    const videos = batches.flatMap(batch => batch.status === "fulfilled" ? batch.value : []);
    const missing = batches.filter(batch => batch.status === "rejected").length;
    const counts = new Map<string, number>();
    batches.forEach((batch, i) => { if (batch.status === "fulfilled") counts.set(events[i].id, batch.value.length); });
    return { videos, missing, counts };
  }, JSON.stringify(events.map(event => event.id)), 20000);
  const reviews = data?.videos.filter(video => video.status === "NEEDS_REVIEW")
    .sort((a, b) => a.submittedAt.localeCompare(b.submittedAt)) ?? [];
  const titles = new Map(events.map(event => [event.id, event.title]));

  return <><section className="overview" aria-label="Brand dashboard">
    <div className="dashboard-panels">
      <section className="budget-card">
        <h2><Wallet size={22} aria-hidden />Held for payouts</h2>
        <strong>{eur(held)}</strong>
        <p>Across {open.length} open {open.length === 1 ? "event" : "events"}</p>
        <dl>
          <div><dt>Available</dt><dd>{eur(cents(held - promised))}</dd></div>
          <div><dt>Promised</dt><dd>{eur(promised)}</dd></div>
          <div><dt>Paid out</dt><dd>{eur(paid)}</dd></div>
        </dl>
      </section>
      <section className="panel video-activity">
        {!data ? <Waiting error={error} retry={reload} /> : data.missing === events.length
          ? <Waiting error="Couldn’t load video activity." retry={reload} />
          : <Activity videos={data.videos} />}
      </section>
    </div>
    {data && data.missing < events.length && <Performance videos={data.videos} />}
    {data && data.missing > 0 && data.missing < events.length && <div className="notice" role="status">
      Dashboard totals and reviews are missing {data.missing} {data.missing === 1 ? "event" : "events"}.
      <button className="text-button" onClick={reload}>Try again</button>
    </div>}
    {reviews.length > 0 && <section className="panel review-queue">
      <h2>Needs review <span className="badge wait">{reviews.length}</span></h2>
      <ul>{reviews.map(video => <li key={video.id}>
        <Link href={`/brand/events/${video.campaignId}/videos/${video.id}`}>
          <span><strong>{titles.get(video.campaignId)}</strong>
            <small>{PLATFORM[video.platform]} · {moment(video.submittedAt)} · {video.caption}</small>
          </span>
          <span>Review <ArrowRight size={17} aria-hidden /></span>
        </Link>
      </li>)}</ul>
    </section>}
  </section>
  <EventList events={events} counts={data?.counts} />
  {data && !data.missing ? <EventDot campaigns={events} videos={data.videos} overview /> : <Dot />}</>;
}

function Performance({ videos }: { videos: Submission[] }) {
  const ids = videos.filter(video => video.payoutStatus === "PAID").map(video => video.id).sort();
  const { data, error, reload } = useLoad(async () => {
    const results = await Promise.allSettled(ids.map(id => api.scorecard(id)));
    const cards = results.flatMap(result => result.status === "fulfilled" && result.value ? [result.value] : []);
    const measured = cards.filter(card => card.metrics.views !== null && !card.metrics.fraudSuspected);
    const views = measured.reduce((sum, card) => sum + (card.metrics.views ?? 0), 0);
    const cost = measured.reduce((sum, card) => sum + card.payoutGrossEur, 0);
    const emv = measured.reduce((sum, card) => sum + card.emvEur, 0);
    const engaged = measured.filter(card => card.metrics.engagementRatio !== null);
    const base = engaged.reduce((sum, card) => sum + (card.metrics.views ?? 0), 0);
    const interactions = engaged.reduce((sum, card) => sum + (card.metrics.views ?? 0) * (card.metrics.engagementRatio ?? 0), 0);
    return { views, cost, emv, engagement: base ? percent(interactions / base) : "—", measured: measured.length, missing: cards.length < ids.length };
  }, JSON.stringify(ids));
  if (!data) return <Waiting error={error} retry={reload} what="Loading performance…" />;
  const cpv = data.views ? data.cost / data.views : null;
  return <section className="panel stack performance">
    <div className="between"><h2>Performance</h2>
      <span className="muted">{isMock && "Demo · "}{data.measured} of {ids.length} paid videos with measured views</span>
    </div>
    <dl>{[
      ["Views", data.measured ? count(data.views) : "—"],
      ["Engagement", data.engagement],
      ["Earned media value", data.measured ? eur(cents(data.emv)) : "—"],
      ["Cost per view", cpv === null ? "—" : cpv < 0.0001 ? "< €0.0001" : "€" + cpv.toFixed(4)],
    ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {data.missing && <p className="muted">Some reports are unavailable. <button className="text-button" onClick={reload}>Try again</button></p>}
  </section>;
}

function Activity({ videos }: { videos: Submission[] }) {
  const [verified, setVerified] = useState(false);
  const dates = Array.from({ length: 7 }, (_, index) => {
    const date = new Date();
    date.setDate(date.getDate() - 6 + index);
    return date;
  });
  const totals = dates.map(date => videos.filter(video =>
    (!verified || video.status === "VERIFIED") && new Date(video.submittedAt).toDateString() === date.toDateString()
  ).length);
  const peak = Math.max(...totals, 1);
  return <>
    <div className="between">
      <h2><FilmStrip size={21} aria-hidden />Video activity</h2>
      <div className="tabs" role="group" aria-label="Video activity">
        <button aria-pressed={!verified} onClick={() => setVerified(false)}>All</button>
        <button aria-pressed={verified} onClick={() => setVerified(true)}>Verified</button>
      </div>
    </div>
    <p><strong>{totals.reduce((sum, n) => sum + n, 0)}</strong> in the last 7 days</p>
    <ol className="week-plot">
      {dates.map((date, index) => <li key={date.toDateString()} title={date.toLocaleDateString()}>
        <span style={{ height: `${totals[index] / peak * 68}%` }}><b>{totals[index]}</b></span>
        {date.toLocaleDateString("en-GB", { weekday: "short" })}
      </li>)}
    </ol>
  </>;
}
