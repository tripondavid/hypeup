"use client";

import { useState, type FormEvent } from "react";
import type { Campaign } from "@contracts/types";
import { api } from "@/lib/api";
import { eventRules, ruleOf } from "@/lib/event-rules";
import { cents, eur } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { Dialog } from "./ui";

export function TopUpDialog({ event, amount, slots, ruleId, onClose, onDone }: {
  event: Campaign; /** Absent = the price of one video. */ amount?: number; slots?: number; ruleId?: string; onClose: () => void; onDone: () => void;
}) {
  const { busy, message, run } = useAction();
  const rules = eventRules(event);
  const [chosen, setChosen] = useState(ruleId);
  const suggested = chosen === ruleId; // the amount and slots were worked out for this rule
  function submit(change: FormEvent<HTMLFormElement>) {
    change.preventDefault();
    const form = new FormData(change.currentTarget);
    run(async () => {
      await api.topUp(event.id, cents(Number(form.get("amount"))), form.get("videos") ? Number(form.get("videos")) : undefined, chosen);
      onDone();
      onClose();
    });
  }
  return <Dialog title="Top up the budget" onClose={onClose}>
    <form className="stack" onSubmit={submit}>
      {rules.length > 1 && <label>Rule<select value={chosen ?? ""} onChange={change => setChosen(change.target.value || undefined)}>
        {rules.map(rule => <option key={rule.id ?? ""} value={rule.id ?? ""}>{rule.name} · {eur(rule.payoutPerVideoEur)} per video</option>)}
      </select><small>Only this rule’s videos can use the money.</small></label>}
      <div className="fields" key={chosen ?? ""}>
        <label>Amount, €<input type="number" name="amount" min={1} step="0.01" defaultValue={(suggested && amount) || ruleOf(event, chosen).payoutPerVideoEur} required autoFocus /></label>
        <label>Extra videos<input type="number" name="videos" min={0} defaultValue={suggested ? slots : undefined} placeholder="Automatic" /></label>
      </div>
      <p className="muted">Leave extra videos blank to add one slot per full video price. Videos waiting for budget are paid first, oldest first. Payments are simulated in this version.</p>
      {message && <p className="error" role="alert">{message}</p>}
      <div className="row"><button className="button primary" disabled={busy}>{busy ? "Adding…" : "Top up"}</button><button type="button" className="button" onClick={onClose}>Cancel</button></div>
    </form>
  </Dialog>;
}
