"use client";

import { useState } from "react";
import type { BenchmarkRow, MarketplaceFunnel, PlatformAnalytics } from "@contracts/types";
import { api, isMock, type AnalyticsFilter } from "@/lib/api";
import { count, eur, PLATFORM } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { Filters, periodNote, Reasons, Stats } from "./analytics";
import { MoneyChart, VideosChart } from "./charts";
import { Waiting } from "./ui";
import { Dot } from "./dot";

/** HypeUp team → Platform: the whole marketplace, its revenue, quality, niches and the data HypeUp holds. */
export function PlatformScreen() {
  const [filter, setFilter] = useState<AnalyticsFilter>({ days: 30 });
  const { data, error, reload } = useLoad(() => api.platformAnalytics(filter), `platform:${JSON.stringify(filter)}`, 10000);
  const header = <div className="page-header"><div><h1>Platform</h1><p className="muted">Everything on HypeUp, for the team. Brands and creators never see this page.</p></div></div>;
  const filters = <Filters filter={filter} onChange={setFilter} />;
  if (!data) return <>{header}{filters}<Waiting error={error} retry={reload} what="Loading platform analytics…" /></>;
  const p: PlatformAnalytics = data;
  const note = `${isMock ? "Demo data · " : ""}${periodNote(filter)}`;
  return <>
    {header}
    {filters}
    <Dot scope={{ team: true, days: filter.days }} />
    <section className="panel chart-row">
      <VideosChart points={p.timeline} />
      <MoneyChart points={p.timeline} title="Platform fees per day" />
    </section>
    {p.economics && <Stats title="Unit economics" note={`${note} · AI cost in USD as billed, fees in EUR`} stats={[
      ["AI cost per check", usd(p.economics.aiCostPerCheckUsd), `${count(p.economics.checks)} checks · ${usd(p.economics.aiCostUsd)} in total`],
      ["AI cost per paid video", usd(p.economics.aiCostPerPaidVideoUsd), p.economics.checksPerPaidVideo === undefined ? undefined : `${p.economics.checksPerPaidVideo} checks per paid video`],
      ["Fee per paid video", p.economics.feePerPaidVideoEur === undefined ? "—" : eur(p.economics.feePerPaidVideoEur), "what HypeUp earns"],
      ["Platform revenue", eur(p.feesEur), "fees on paid videos"],
    ]} />}
    {p.funnel && <Funnel funnel={p.funnel} note={note} />}
    {p.coverage && <Stats title="Data coverage" note={`how complete and trustworthy our data is · videos: ${periodNote(filter)}, creators and clips: all`} stats={[
      ["Verified creators", pct(p.coverage.verifiedPct), `${count(p.coverage.verifiedCreators)} of ${count(p.coverage.creators)} connected TikTok or YouTube, and agreed brands see it`],
      ["Videos with real views", pct(p.coverage.withMeasuredViewsPct), `of ${count(p.coverage.videosChecked)} checked videos`],
      ["Videos with transcripts", pct(p.coverage.withTranscriptPct), "spoken words kept for search and checks"],
      ["Clips with transcripts", pct(p.coverage.clipsWithTranscriptPct), `of ${count(p.coverage.clips)} clips · ${pct(p.coverage.creatorsWithTagsPct)} of profiles have tags`],
    ]} />}
    <Benchmarks rows={p.benchmarks} floor={p.benchmarkMinCreators} note={note} />
    <Stats title="Marketplace" note="now · clips in the selected period" stats={[
      ["Brands", count(p.brands)],
      ["Creators", count(p.creators), "creator profiles"],
      ["Events", count(p.events), `${count(p.openEvents)} open`],
      ["Clips generated", count(p.clips), `from ${count(p.recordings)} ${p.recordings === 1 ? "recording" : "recordings"}`],
    ]} />
    <Stats title="Money" note={note} stats={[
      ["Platform revenue", eur(p.feesEur), "fees on paid videos"],
      ["Paid to creators", eur(p.paidToCreatorsEur)],
      ["Held for brands", eur(p.heldEur), "now, across all events"],
      ["Brand budgets", eur(p.budgetEur), `all time · ${eur(p.refundedEur)} returned`],
    ]} />
    <Stats title="Video quality" note={note} stats={[
      ["Received", count(p.videosReceived)],
      ["Paid", count(p.videosPaid)],
      ["Rejected", count(p.videosRejected)],
      ["Pass rate", p.passRatePct === undefined ? "—" : `${p.passRatePct}%`, p.avgCheckSec === undefined ? undefined : `${p.avgCheckSec} s average review`],
    ]} />
    <section className="panel stack">
      <div className="between"><h2>Leaderboards</h2><span className="muted">{note}</span></div>
      <div className="leaderboards">
        <Board title="Top creators" note="by earnings" empty="No videos in this period."
          head={["Creator", "Sent", "Paid", "Pass rate", "Earned"]}
          rows={p.topCreators.map(row => [`${row.handle} · ${PLATFORM[row.platform]}`, count(row.videosSent), count(row.videosPaid),
            row.passRatePct === undefined ? "—" : `${row.passRatePct}%`, eur(row.earnedEur)])} />
        <Board title="Top brands" note="by spend" empty="No brands yet."
          head={["Brand", "Events", "Paid videos", "Spent"]}
          rows={p.topBrands.map(row => [row.name, count(row.events), count(row.videosPaid), eur(row.spentEur)])} />
        <Board title="Top events" note="by paid videos" empty="No events yet."
          head={["Event", "Received", "Paid", "Spent"]}
          rows={p.topEvents.map(row => [`${row.title} · ${row.brandName}`, count(row.videosReceived), count(row.videosPaid), eur(row.spentEur)])} />
      </div>
    </section>
    <Reasons title="Top rejection reasons" reasons={p.topRejectionReasons} empty="No rejected videos in this period." />
    <div className="chart-row">
      <section className="panel stack">
        <h2>Niches</h2>
        {p.topTags.length ? <div className="table-scroll"><table>
          <thead><tr><th>Tag</th><th className="amount">Events</th><th className="amount">Creators</th></tr></thead>
          <tbody>{p.topTags.map(row => <tr key={row.tag}><td>{row.tag}</td><td className="amount">{row.events}</td><td className="amount">{row.creators}</td></tr>)}</tbody>
        </table></div> : <p className="muted">No tags yet.</p>}
      </section>
      <section className="panel stack">
        <h2>Platforms</h2>
        <div className="table-scroll"><table>
          <thead><tr><th>Platform</th><th className="amount">Creators</th><th className="amount">Videos</th></tr></thead>
          <tbody>{p.platforms.map(row => <tr key={row.platform}><td>{PLATFORM[row.platform]}</td><td className="amount">{row.creators}</td><td className="amount">{row.videos}</td></tr>)}</tbody>
        </table></div>
      </section>
    </div>
    <Stats title="Data HypeUp holds" note="all time" stats={[
      ["Accounts", count(p.data.accounts), `${count(p.data.creatorProfiles)} creator profiles`],
      ["Videos checked", count(p.data.scorecards), `${count(p.data.transcripts)} with a transcript`],
      ["Events and offers", `${count(p.data.events)} · ${count(p.data.offers)}`],
      ["Media stored", `${p.data.storageMb.toLocaleString()} MB`, `${count(p.data.recordings)} recordings · ${count(p.data.clips)} clips · ${count(p.data.ledgerRows)} ledger rows`],
    ]} />
  </>;
}

/** One ranked table: position, name, then numbers right-aligned. */
function Board({ title, note, head, rows, empty }: { title: string; note: string; head: string[]; rows: string[][]; empty: string }) {
  return <div className="stack tight">
    <h3>{title} <span className="muted">{note}</span></h3>
    {rows.length ? <div className="table-scroll"><table>
      <thead><tr><th>#</th>{head.map((label, i) => <th key={label} className={i ? "amount" : undefined}>{label}</th>)}</tr></thead>
      <tbody>{rows.map((cells, rank) => <tr key={rank}>
        <td className="muted">{rank + 1}</td>{cells.map((cell, i) => <td key={i} className={i ? "amount" : undefined}>{cell}</td>)}
      </tr>)}</tbody>
    </table></div> : <p className="muted">{empty}</p>}
  </div>;
}

const usd = (value?: number) => value === undefined ? "—" : value === 0 ? "$0" : value < 0.01 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
const pct = (value?: number) => value === undefined ? "—" : `${value}%`;

/** Videos received to paid as one horizontal bar per step, each sized against the videos received. */
function Funnel({ funnel: f, note }: { funnel: MarketplaceFunnel; note: string }) {
  const steps: [string, number, string?][] = [
    ["Videos received", f.videosReceived],
    ["Passed every rule", f.videosPassed, f.videosReceived ? `${Math.round(100 * f.videosPassed / f.videosReceived)}% of received` : undefined],
    ["Paid", f.videosPaid, f.videosReceived ? `${Math.round(100 * f.videosPaid / f.videosReceived)}% of received` : undefined],
  ];
  const top = Math.max(f.videosReceived, 1);
  return <section className="panel stack">
    <div className="between"><h2>Marketplace funnel</h2><span className="muted">{note}</span></div>
    <div className="funnel">
      <p className="muted">{count(f.eventsWithVideos)} of {count(f.events)} events got videos
        {f.medianHoursToFirstVideo !== undefined && <> · first video {f.medianHoursToFirstVideo < 1 ? "within the first hour" : `after ${f.medianHoursToFirstVideo} h`} (median)</>}</p>
      {steps.map(([label, value, hint]) => <div key={label} className="funnel-step">
        <span>{label}</span>
        <span className="funnel-bar"><span style={{ width: `${Math.max(value ? 2 : 0, 100 * value / top)}%` }} /></span>
        <strong>{count(value)}</strong>{hint ? <small className="muted">{hint}</small> : <small />}
      </div>)}
    </div>
    <dl className="figures">
      <div className="figure"><strong>{eur(f.gmvEur)}</strong><span>GMV: paid out for videos, fees included</span></div>
      <div className="figure"><strong>{pct(f.takeRatePct)}</strong><span>take rate (fees ÷ GMV)</span></div>
    </dl>
  </section>;
}

const DIMENSIONS: [BenchmarkRow["dimension"], string][] = [["TAG", "Niche"], ["CITY", "City"], ["PLATFORM", "Platform"]];

/** Market numbers per niche, city or platform: the data product. Small segments stay hidden to protect creators. */
function Benchmarks({ rows, floor, note }: { rows: BenchmarkRow[]; floor: number; note: string }) {
  const [dimension, setDimension] = useState<BenchmarkRow["dimension"]>("TAG");
  const shown = rows.filter(row => row.dimension === dimension);
  const hidden = shown.filter(row => row.hidden).length;
  return <section className="panel stack">
    <div className="between">
      <div><h2>Benchmarks</h2><p className="muted">What creators cost and deliver, per segment · {note}</p></div>
      <div className="tabs" role="group" aria-label="Benchmark by">
        {DIMENSIONS.map(([key, label]) => <button key={key} type="button" aria-pressed={dimension === key} onClick={() => setDimension(key)}>{label}</button>)}
      </div>
    </div>
    {shown.length ? <div className="table-scroll"><table>
      <thead><tr><th>{DIMENSIONS.find(([key]) => key === dimension)?.[1]}</th><th className="amount">Creators</th><th className="amount">Videos</th>
        <th className="amount">Pass rate</th><th className="amount">Median price</th><th className="amount">Avg. views</th>
        <th className="amount">Per 1,000 views</th><th>Top rejection reason</th></tr></thead>
      <tbody>{shown.map(row => <tr key={row.segment}>
        <td>{row.dimension === "PLATFORM" ? PLATFORM[row.segment as keyof typeof PLATFORM] ?? row.segment : row.segment}</td>
        {row.hidden
          ? <td colSpan={7} className="muted">Hidden: fewer than {floor} creators, so no one’s prices or results can be identified</td>
          : <>
            <td className="amount">{count(row.creators ?? 0)}</td><td className="amount">{count(row.videos ?? 0)}</td>
            <td className="amount">{row.passRatePct === undefined ? "—" : `${row.passRatePct}%`}</td>
            <td className="amount">{row.medianCostPerPaidVideoEur === undefined ? "—" : eur(row.medianCostPerPaidVideoEur)}</td>
            <td className="amount">{row.avgViews === undefined ? "—" : count(row.avgViews)}</td>
            <td className="amount">{row.costPer1000ViewsEur === undefined ? "—" : eur(row.costPer1000ViewsEur)}</td>
            <td className="muted">{row.topRejectionReason ?? "—"}</td>
          </>}
      </tr>)}</tbody>
    </table></div> : <p className="muted">No videos in this period.</p>}
    {hidden > 0 && <p className="muted">{hidden} of {shown.length} segments are hidden until at least {floor} creators are in them.
      Benchmarks are anonymous by design: the numbers brands could buy describe a market, never a person.</p>}
  </section>;
}
