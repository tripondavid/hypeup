"use client";

import Link from "next/link";
import { approval } from "@/lib/payouts";
import { TopUpDialog } from "./top-up";
import { useState } from "react";
import { SharePanel } from "./publish";
import { CheckCircle, CircleDashed, CircleNotch, Clock, MinusCircle, Warning, XCircle } from "@phosphor-icons/react";
import { RULE_KEYS, type AccountRole, type AuditedFrame, type AuditScorecard, type Submission } from "@contracts/types";
import { api, isMock } from "@/lib/api";
import { eventRules, ruleOf } from "@/lib/event-rules";
import { clock, count, eur, isChecking, percent, PLATFORM, RULE_NAMES, RULE_RESULT, submissionState } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { Badge, Picture, Video, Waiting } from "./ui";

const ICON = { PASSED: CheckCircle, FAILED: XCircle, SKIPPED: MinusCircle, WAITING: Clock, ERROR: Warning };
const VERDICT = { good: CheckCircle, bad: XCircle, wait: Clock, busy: CircleNotch, muted: MinusCircle };

export function SubmissionScreen({ id, viewer }: { id: string; viewer: AccountRole }) {
  // Remembers whether the check was seen running, so only a fresh result plays the reveal.
  const [watched, setWatched] = useState(false);
  const { data, error, reload } = useLoad(async () => {
    const submission = await api.submission(id);
    if (isChecking(submission.status)) setWatched(true);
    const [card, event] = await Promise.all([api.scorecard(id), api.campaign(submission.campaignId)]);
    return { submission, card, rule: eventRules(event).length > 1 ? ruleOf(event, submission.ruleId).name : undefined };
  }, id, 2000);
  if (!data) return <Waiting error={error} retry={reload} />;
  const { submission, card, rule } = data;
  return <div className="stack">
    {error && <p className="error" role="status">{error}</p>}
    <Verdict submission={submission} card={card} viewer={viewer} onChange={reload} />
    <div className="split">
      <section className="panel stack">
        <div className="between"><h2>Rule check{rule && <span className="muted"> · {rule}</span>}</h2>{isMock && <span className="muted">Demo: speech, logo and view results are samples</span>}</div>
        <Checks card={card} reveal={watched} />
      </section>
      <div className="stack">
        <section className="panel stack">
          <Video url={submission.videoUrl} label="Submitted video" />
          <p className="prose">{submission.caption}</p>
          <p className="row muted">{PLATFORM[submission.platform]}{submission.postUrl && /^https?:/.test(submission.postUrl)
            && <a className="text-button" href={submission.postUrl} target="_blank" rel="noreferrer">Open the post</a>}</p>
        </section>
        {viewer === "INFLUENCER" && <SharePanel submissionId={submission.id} caption={submission.caption} />}
        {card && <Evidence card={card} viewer={viewer} />}
      </div>
    </div>
  </div>;
}

function Verdict({ submission, card, viewer, onChange }: { submission: Submission; card: AuditScorecard | null; viewer: AccountRole; onChange: () => void }) {
  const state = submissionState(submission, viewer === "INFLUENCER" ? "INFLUENCER" : "BRAND");
  const Icon = VERDICT[state.tone];
  return <section className="panel stack" aria-live="polite">
    <div className="between" style={{ flexWrap: "wrap" }}>
      <div className={`verdict ${state.tone}`}>
        <Icon size={46} weight={state.tone === "busy" ? "bold" : "fill"} aria-hidden />
        <div><h2>{state.label}</h2><p className="muted">{state.hint}</p></div>
      </div>
      {viewer === "BRAND" && submission.status === "AWAITING_METRICS" && <RecheckViews id={submission.id} onDone={onChange} />}
      {viewer === "BRAND" && submission.status === "NEEDS_REVIEW" && <Review submission={submission} onDone={onChange} />}
    </div>
    {viewer === "INFLUENCER" && submission.status === "REJECTED" &&
      <Link className="button primary" href={`/influencer/events/${submission.campaignId}?retry=${encodeURIComponent(submission.id)}`}>Fix and resubmit</Link>}
    {submission.payoutStatus === "PAID" && card && card.payoutGrossEur > 0 && <div className="payout">
      <div className="figure"><strong>{eur(card.payoutReleasedEur)}</strong><span>{viewer === "BRAND" ? "paid to the influencer" : "added to your wallet"}</span></div>
      <p className="muted">{eur(card.payoutGrossEur)} price − {eur(card.feeEur)} HypeUp fee</p>
    </div>}
  </section>;
}

export function RecheckViews({ id, onDone }: { id: string; onDone: () => void }) {
  const { busy, message, run } = useAction();
  return <div className="stack tight">
    <button className="button" disabled={busy} onClick={() => run(async () => { await api.recheckViews(id); onDone(); })}>{busy ? "Checking…" : "Re-check views"}</button>
    {message && <p className="error" role="alert">{message}</p>}
  </div>;
}

async function reviewBudget(video: Submission) {
  const id = video.campaignId;
  const [event, videos, offers] = await Promise.all([api.campaign(id), api.submissions(id), video.offerId ? api.offers(id) : []]);
  return { event, ...approval(event, video, videos, offers.find(offer => offer.id === video.offerId)) };
}

function Review({ submission, onDone }: { submission: Submission; onDone: () => void }) {
  const { busy, message, run } = useAction();
  const [adding, setAdding] = useState(false);
  const { data, error, reload } = useLoad(() => reviewBudget(submission), submission.id, 5000);
  const decide = (approve: boolean) => run(async () => {
    if (approve) {
      const current = await reviewBudget(submission);
      if (!current.price || current.price !== data?.price) {
        await reload();
        throw new Error("Budget changed. Check the latest amount before approving.");
      }
    }
    await api.review(submission.id, approve);
    await onDone();
  });
  return <div className="stack tight">
    <p className="muted">{error || data?.reason || data?.note || "Checking available funds…"}</p>
    {!!data?.topUp?.queued && <small>{data.topUp.queued} waiting for payment first. Suggested top-up includes them.</small>}
    <div className="row">
      {data?.topUp && <button className="button primary" disabled={busy} onClick={() => setAdding(true)}>Top up budget</button>}
      <button className="button primary" disabled={busy || !!error || !data?.price} onClick={() => decide(true)}>
        Approve{data?.price ? " · " + eur(data.price) : ""}
      </button>
      <button className="button" disabled={busy} onClick={() => decide(false)}>Reject</button>
    </div>
    {adding && data?.topUp && <TopUpDialog event={data.event} amount={data.topUp.amount} slots={data.topUp.slots} ruleId={submission.ruleId}
      onClose={() => setAdding(false)} onDone={reload} />}
    {message && <p className="error" role="alert">{message}</p>}
  </div>;
}

function Checks({ card, reveal }: { card: AuditScorecard | null; reveal: boolean }) {
  return <ul className={card && reveal ? "check-list reveal" : "check-list"}>{RULE_KEYS.map((key, i) => {
    const check = card?.ruleChecks.find(row => row.ruleKey === key);
    const { label, tone } = check ? RULE_RESULT[check.result] : { label: "Checking", tone: "muted" as const };
    const Icon = check ? ICON[check.result] : CircleDashed;
    // The key changes with the result, so a row that just arrived plays its entrance.
    return <li key={`${key} ${check?.result}`} style={{ "--i": i } as React.CSSProperties}>
      <Icon className={tone} size={21} weight={check ? "fill" : "regular"} aria-hidden />
      <div><h3>{RULE_NAMES[key]}</h3>{check && <p>{check.evidence}</p>}</div>
      <span className={`result ${tone}`}>{label}</span>
    </li>;
  })}</ul>;
}

function Evidence({ card, viewer }: { card: AuditScorecard; viewer: AccountRole }) {
  const { metrics } = card;
  const frames = viewer === "BRAND" ? card.auditedFrames : [];
  if (!frames.length && metrics.views === null && !metrics.fraudSuspected && !card.transcript) return null;
  return <section className="panel stack">
    {frames.length > 0 && <>
      <h2>Frames checked</h2>
      <div className="frames">{[...frames].sort((a, b) => +!a.detections.length - +!b.detections.length).map(frame => <Frame key={frame.timestampSec} frame={frame} />)}</div>
    </>}
    {metrics.views !== null && <dl className="figures">
      <div className="figure"><strong>{count(metrics.views)}</strong><span>views</span></div>
      {metrics.engagementRatio !== null && <div className="figure"><strong>{percent(metrics.engagementRatio)}</strong><span>engagement</span></div>}
      <div className="figure"><strong>{eur(card.emvEur)}</strong><span>estimated media value</span></div>
    </dl>}
    {metrics.fraudSuspected && <Badge tone="bad">Views look unusual for this engagement</Badge>}
    {card.transcript && <details open><summary>What was said</summary><p className="prose" lang="ro">{card.transcript}</p></details>}
  </section>;
}

function Frame({ frame }: { frame: AuditedFrame }) {
  const [missing, setMissing] = useState(false);
  return <figure>
    <div className={missing ? "frame missing" : "frame"}>
      {missing ? <span>No image for this frame</span> : <Picture url={frame.imageUrl} alt={`Frame at ${clock(frame.timestampSec)}`} onMissing={() => setMissing(true)} />}
      {!missing && frame.detections.map(({ label, isCompetitor, box2d: [top, left, bottom, right] }, i) => <span key={i} className={isCompetitor ? "box rival" : "box"} title={label}
        style={{ top: `${top / 10}%`, left: `${left / 10}%`, width: `${(right - left) / 10}%`, height: `${(bottom - top) / 10}%` }} />)}
    </div>
    <figcaption>{clock(frame.timestampSec)} · {frame.detections.length
      ? frame.detections.map(row => `${row.label}${row.isCompetitor ? " (competitor)" : ""}, ${row.screenAreaPct}%`).join(" · ") : "No logo"}</figcaption>
  </figure>;
}
