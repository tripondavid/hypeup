"use client";

import type { FormEvent } from "react";
import type { Campaign } from "@contracts/types";
import { api } from "@/lib/api";
import { cents } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { Dialog } from "./ui";

export function TopUpDialog({ event, amount, slots, onClose, onDone }: { event: Campaign; amount: number; slots?: number; onClose: () => void; onDone: () => void }) {
  const { busy, message, run } = useAction();
  function submit(change: FormEvent<HTMLFormElement>) {
    change.preventDefault();
    const form = new FormData(change.currentTarget);
    run(async () => {
      await api.topUp(event.id, cents(Number(form.get("amount"))), form.get("videos") ? Number(form.get("videos")) : undefined);
      onDone();
      onClose();
    });
  }
  return <Dialog title="Top up the budget" onClose={onClose}>
    <form className="stack" onSubmit={submit}>
      <div className="fields">
        <label>Amount, €<input type="number" name="amount" min={1} step="0.01" defaultValue={amount} required autoFocus /></label>
        <label>Extra videos<input type="number" name="videos" min={0} defaultValue={slots} placeholder="Automatic" /></label>
      </div>
      <p className="muted">Leave extra videos blank to add one slot per full video price. Videos waiting for budget are paid first, oldest first. Payments are simulated in this version.</p>
      {message && <p className="error" role="alert">{message}</p>}
      <div className="row"><button className="button primary" disabled={busy}>{busy ? "Adding…" : "Top up"}</button><button type="button" className="button" onClick={onClose}>Cancel</button></div>
    </form>
  </Dialog>;
}
