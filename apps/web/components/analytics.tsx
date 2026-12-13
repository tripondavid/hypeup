"use client";

import { useState } from "react";
import Link from "next/link";
import type { BrandAnalytics, EventResults, InfluencerAnalytics, RejectionReason } from "@contracts/types";
import { api, isMock, type AnalyticsFilter } from "@/lib/api";
import { count, eur } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { MoneyChart, VideosChart } from "./charts";
import { Waiting } from "./ui";
import { Dot } from "./dot";

type Stat = [label: string, value: string, hint?: string];

/** A row of big numbers, same look as the dashboard's Performance box. */
export function Stats({ title, note, stats }: { title: string; note?: string; stats: Stat[] }) {
  return <section className="panel stack performance">
    <div className="between"><h2>{title}</h2>{note && <span className="muted">{note}</span>}</div>
    <dl>{stats.map(([label, value, hint]) => <div key={label}>
      <dt>{label}</dt><dd>{value}</dd>{hint && <p className="muted">{hint}</p>}
    </div>)}</dl>
  </section>;
}

export function Reasons({ title, reasons, empty }: { title: string; reasons: RejectionReason[]; empty: string }) {
  return <section className="panel stack">
    <h2>{title}</h2>
    {reasons.length
      ? <ul className="stack tight">{reasons.map(reason => <li key={reason.label} className="between">
          <span>{reason.label}</span><strong>{reason.count} {reason.count === 1 ? "video" : "videos"}</strong>
        </li>)}</ul>
      : <p className="muted">{empty}</p>}
  </section>;
}

const money = (value?: number) => value === undefined ? "—" : eur(value);
export const PERIODS: [AnalyticsFilter["days"], string][] = [[7, "7 days"], [30, "30 days"], [90, "90 days"], [undefined, "All time"]];

/** One row above the charts: the period, then which event. Changing either reloads the whole page's numbers. */
export function Filters({ filter, onChange, events }: {
  filter: AnalyticsFilter; onChange: (next: AnalyticsFilter) => void; events?: { id: string; title: string }[];
}) {
  return <div className="analytics-filters">
    <div className="tabs" role="group" aria-label="Period">
      {PERIODS.map(([days, label]) => <button key={label} type="button" aria-pressed={filter.days === days}
        onClick={() => onChange({ ...filter, days })}>{label}</button>)}
    </div>
    {events && <label className="row">
      <span className="muted">Event</span>
      <select value={filter.campaignId ?? ""} onChange={event => onChange({ ...filter, campaignId: event.target.value || undefined })}>
        <option value="">All events</option>
        {events.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select>
    </label>}
  </div>;
}

export const periodNote = (filter: AnalyticsFilter) => filter.days ? `last ${filter.days} days` : "all time";
const sample = isMock ? "Demo data · " : "";

/** Brand → Analytics: what all events cost and achieved, then one row per event. */
export function BrandAnalyticsScreen() {
  const [filter, setFilter] = useState<AnalyticsFilter>({ days: 30 });
  const { data: all } = useLoad(() => api.campaigns(true), "brand-analytics-events");
  const { data, error, reload } = useLoad(() => api.brandAnalytics(filter), `brand-analytics:${JSON.stringify(filter)}`, 5000);
  const filters = <Filters filter={filter} onChange={setFilter} events={(all ?? []).map(k => ({ id: k.id, title: k.title }))} />;
  if (!data) return <><Header />{filters}<Waiting error={error} retry={reload} what="Loading analytics…" /></>;
  const t = data.totals;
  return <>
    <Header />
    {filters}
    <Dot scope={filter} />
    <section className="panel chart-row">
      <VideosChart points={data.timeline} />
      <MoneyChart points={data.timeline} title="Spent per day" />
    </section>
    <Stats title="Money" note={`${sample}${periodNote(filter)} · ${data.events.length} ${data.events.length === 1 ? "event" : "events"}`} stats={[
      ["Budget", eur(t.budgetEur), "starting budgets plus top-ups"],
      ["Spent", eur(t.spentEur), "paid to creators, fee included"],
      ["Still held", eur(t.heldEur), "returned to you if unused"],
      ["Cost per paid video", money(t.costPerPaidVideoEur)],
    ]} />
    <Stats title="Videos" stats={[
      ["Received", count(t.videosReceived), `from ${count(t.creators)} ${t.creators === 1 ? "creator" : "creators"}`],
      ["Paid", count(t.videosPaid)],
      ["Rejected", count(t.videosRejected)],
      ["Waiting", count(t.videosWaiting), "checking, review or budget"],
    ]} />
    <Stats title="Automated review" stats={[
      ["Budget protected", eur(t.blockedEur), "not paid out for videos that broke your rules"],
      ["Rejection rate", t.videosReceived ? `${Math.round(100 * t.videosRejected / t.videosReceived)}%` : "—", "of videos received"],
      ["Average review time", t.avgCheckSec === undefined ? "—" : `${t.avgCheckSec} s`, "per video"],
      ["Clips generated", count(t.clips), `from ${count(t.recordings)} ${t.recordings === 1 ? "recording" : "recordings"}`],
    ]} />
    <Stats title="Reach" note={t.views === undefined ? "Needs paid videos sent with a post link" : `${sample}paid videos with measured views`} stats={[
      ["Views", t.views === undefined ? "—" : count(t.views)],
      ["Earned media value", t.views === undefined ? "—" : eur(t.emvEur)],
      ["Value per €1 spent", t.emvPerEuroSpent === undefined ? "—" : `€${t.emvPerEuroSpent.toFixed(2)}`],
      ["Cost per 1,000 views", money(t.costPer1000ViewsEur)],
    ]} />
    <Reasons title="Top rejection reasons" reasons={t.topRejectionReasons} empty="No rejected videos yet." />
    <section className="panel stack">
      <h2>By event</h2>
      {data.events.length ? <div className="table-scroll"><table>
        <thead><tr><th>Event</th><th className="amount">Received</th><th className="amount">Paid</th><th className="amount">Rejected</th>
          <th className="amount">Spent</th><th className="amount">Protected</th><th className="amount">Clips</th></tr></thead>
        <tbody>{data.events.map((e: EventResults) => <tr key={e.campaignId}>
          <td><Link href={`/brand/events/${e.campaignId}`}>{e.title}</Link></td>
          <td className="amount">{e.videosReceived}</td><td className="amount">{e.videosPaid}</td><td className="amount">{e.videosRejected}</td>
          <td className="amount">{eur(e.spentEur)}</td><td className="amount">{eur(e.blockedEur)}</td><td className="amount">{e.clips}</td>
        </tr>)}</tbody>
      </table></div> : <p className="muted">No events yet. <Link href="/brand/events/new">Create one</Link>.</p>}
    </section>
  </>;
}

/** Influencer → Analytics: earnings, pass rate and what to fix. */
export function InfluencerAnalyticsScreen() {
  const [filter, setFilter] = useState<AnalyticsFilter>({ days: 30 });
  const { data: all } = useLoad(() => api.influencerAnalytics(), "influencer-analytics-events");
  const { data, error, reload } = useLoad(() => api.influencerAnalytics(filter), `influencer-analytics:${JSON.stringify(filter)}`, 5000);
  const filters = <Filters filter={filter} onChange={setFilter} events={(all?.events ?? []).map(e => ({ id: e.campaignId, title: e.title }))} />;
  if (!data) return <><Header />{filters}<Waiting error={error} retry={reload} what="Loading analytics…" /></>;
  const m: InfluencerAnalytics = data;
  return <>
    <Header />
    {filters}
    <section className="panel chart-row">
      <VideosChart points={m.timeline} verb="sent" />
      <MoneyChart points={m.timeline} title="Earned per day" />
    </section>
    <Stats title="Earnings" note={`${isMock ? "Demo data · " : ""}${periodNote(filter)}`} stats={[
      ["Earned", eur(m.earnedEur), "after the platform fee"],
      ["Per paid video", money(m.avgEarnedPerPaidVideoEur)],
      ["Passed, waiting for budget", count(m.videosAwaitingBudget), "paid when the brand adds budget"],
      ["Events", count(m.events.length)],
    ]} />
    <Stats title="Videos" stats={[
      ["Sent", count(m.videosSent)],
      ["Paid", count(m.videosPaid)],
      ["Rejected", count(m.videosRejected)],
      ["Pass rate", m.passRatePct === undefined ? "—" : `${m.passRatePct}%`, "of videos already decided"],
    ]} />
    {m.views !== undefined && <Stats title="Reach" note="paid videos with measured views" stats={[
      ["Views", count(m.views)],
      ["Earned media value", eur(m.emvEur)],
    ]} />}
    <Reasons title="What to fix next time" reasons={m.topRejectionReasons} empty="None of your videos were rejected." />
    <section className="panel stack">
      <h2>By event</h2>
      {m.events.length ? <div className="table-scroll"><table>
        <thead><tr><th>Event</th><th className="amount">Sent</th><th className="amount">Paid</th><th className="amount">Rejected</th><th className="amount">Earned</th></tr></thead>
        <tbody>{m.events.map(e => <tr key={e.campaignId}>
          <td><Link href={`/influencer/events/${e.campaignId}`}>{e.title}</Link></td>
          <td className="amount">{e.videosSent}</td><td className="amount">{e.videosPaid}</td><td className="amount">{e.videosRejected}</td>
          <td className="amount">{eur(e.earnedEur)}</td>
        </tr>)}</tbody>
      </table></div> : <p className="muted">No videos yet. <Link href="/influencer">Find an event</Link>.</p>}
    </section>
  </>;
}

function Header() {
  return <div className="page-header"><div><h1>Analytics</h1></div></div>;
}
