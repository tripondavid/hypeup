"use client";

import { useState } from "react";
import Link from "next/link";
import { Bank } from "@phosphor-icons/react";
import { api } from "@/lib/api";
import { cents, day, eur } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { useAccount } from "./shell";
import { Dialog, Ledger, Waiting } from "./ui";

/** Where money leaves HypeUp. Not connected to a bank: it says so instead of pretending to pay out. */
function Withdraw({ amount }: { amount: number }) {
  const [open, setOpen] = useState(false);
  return <div>
    <button className="button primary" disabled={amount <= 0} onClick={() => setOpen(true)}><Bank size={18} aria-hidden /> Withdraw</button>
    {open && <Dialog title="Withdraw to your bank" onClose={() => setOpen(false)}>
      <div className="figure"><strong>{eur(amount)}</strong><span>to your bank account</span></div>
      <p>Withdrawals aren’t connected yet. Payments are simulated in this version, so no money moves.</p>
      <button className="button" onClick={() => setOpen(false)}>Close</button>
    </Dialog>}
  </div>;
}

export function WalletScreen() {
  const { influencer } = useAccount();
  const { data: rows, error, reload } = useLoad(() => api.myLedger(), "wallet", 3000);
  const { data: details } = useLoad(async () => {
    const eventIds = [...new Set(rows?.map(row => row.campaignId))];
    const videoIds = [...new Set(rows?.flatMap(row => row.submissionId ?? []))];
    const [events, videos] = await Promise.all([
      Promise.all(eventIds.map(async id => [id, await api.campaign(id).then(event => event.title).catch(() => undefined)] as const)),
      Promise.all(videoIds.map(async id => [id, await api.submission(id).then(video => video.caption).catch(() => undefined)] as const)),
    ]);
    return { titles: new Map(events), captions: new Map(videos) };
  }, JSON.stringify(rows?.map(row => row.id) ?? []));
  const balance = influencer?.walletBalanceEur ?? 0;
  return <>
    <div className="page-header"><div><h1>Wallet</h1></div></div>
    <div className="stack">
      <section className="panel held"><div className="figure" aria-live="polite"><strong>{eur(balance)}</strong><span>available to withdraw, after the HypeUp fee</span></div>
        <Withdraw amount={balance} />
        <p className="muted">Payments are simulated in this version.</p></section>
      {!rows ? <Waiting error={error} retry={reload} /> : rows.length ? <section className="panel stack"><h2>Payouts</h2><Ledger rows={rows} viewer="INFLUENCER" {...details} /></section>
        : <div className="panel empty"><p>You’re paid here as soon as a video passes.</p><Link className="button primary" href="/influencer">See events</Link></div>}
    </div>
  </>;
}

/** Money the brand didn't use comes back when an event ends; the rest is still held by its open events. */
export function BrandWallet() {
  const { data: events, error, reload } = useLoad(async () => Promise.all((await api.campaigns(true)).map(async event => {
    const refunds = (await api.ledger(event.id)).filter(row => row.type === "REFUND");
    return { event, returned: cents(refunds.reduce((sum, row) => sum + row.amountEur, 0)) };
  })), "brand wallet", 5000);
  if (!events) return <Waiting error={error} retry={reload} />;
  const open = events.filter(({ event }) => event.status === "OPEN");
  const refunded = events.filter(({ returned }) => returned > 0);
  const returned = cents(refunded.reduce((sum, row) => sum + row.returned, 0));
  return <>
    <div className="page-header"><div><h1>Wallet</h1></div></div>
    <div className="stack">
      <section className="panel held">
        <div className="figure" aria-live="polite"><strong>{eur(returned)}</strong><span>returned to you, available to withdraw</span></div>
        <Withdraw amount={returned} />
        <p className="muted">Payments are simulated in this version.</p>
      </section>
      <section className="panel stack">
        <div className="between"><h2>Held for payouts</h2><strong>{eur(cents(open.reduce((sum, { event }) => sum + event.escrowRemainingEur, 0)))}</strong></div>
        {open.length ? <ul className="list">{open.map(({ event }) => <li key={event.id}>
          <Link className="main" href={`/brand/events/${event.id}`}><strong>{event.title}</strong> <span className="muted">Open until {day(event.endsAt)}</span></Link>
          <strong>{eur(event.escrowRemainingEur)}</strong>
        </li>)}</ul> : <p className="muted">No open events hold money right now.</p>}
      </section>
      <section className="panel stack">
        <h2>Returned from events</h2>
        {refunded.length ? <ul className="list">{refunded.map(({ event, returned }) => <li key={event.id}>
          <Link className="main" href={`/brand/events/${event.id}`}><strong>{event.title}</strong></Link>
          <strong>+{eur(returned)}</strong>
        </li>)}</ul> : <p className="muted">When an event ends, the money it didn’t use shows up here.</p>}
      </section>
    </div>
  </>;
}
