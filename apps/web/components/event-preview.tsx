"use client";

import { useState } from "react";
import { CheckCircle, Circle } from "@phosphor-icons/react";
import { eur, cents } from "@/lib/format";
import { earnings, FEE_PCT } from "@/lib/payouts";
import { captionHints, captionWithRequirements } from "@/lib/rules";

const rules = { requiredHashtags: ["#NightStage"], requireCampaignDisclosure: true };

export function EventPreview() {
  const [price, setPrice] = useState("120");
  const [quantity, setQuantity] = useState("3");
  const [caption, setCaption] = useState("Front row at sunset.");
  const gross = cents(Number(price));
  const videos = Number(quantity);
  const valid = gross >= 1 && Number.isSafeInteger(Math.round(gross * 100) * videos) && Number.isSafeInteger(videos) && videos > 0;
  const { fee, net } = earnings(gross);
  const hints = captionHints(caption, rules);
  const updated = captionWithRequirements(caption, rules);

  return <div id="preview" className="event-preview">
    <section>
      <h3>Payout calculator</h3>
      <div className="fields">
        <label>Price per video, €<input type="number" min={1} step="0.01" value={price} onChange={event => setPrice(event.target.value)} /></label>
        <label>Number of videos<input type="number" min={1} value={quantity} onChange={event => setQuantity(event.target.value)} /></label>
      </div>
      {valid ? <dl aria-live="polite">
        <div><dt>Brand budget</dt><dd>{eur(cents(gross * videos))}</dd></div>
        <div><dt>Fee per video ({FEE_PCT}%)</dt><dd>{eur(fee)}</dd></div>
        <div><dt>Creator take-home per video</dt><dd>{eur(net)}</dd></div>
      </dl> : <p>Enter a price of at least €1 and a whole number of videos.</p>}
    </section>
    <section>
      <h3>Caption check</h3>
      <label>Sample caption<textarea rows={2} maxLength={2200} value={caption} onChange={event => setCaption(event.target.value)} /></label>
      <div className="caption-rules" aria-live="polite">
        {hints.map(({ label, done }) => <span key={label} className={done ? "met" : ""}>
          {done ? <CheckCircle weight="fill" size={18} aria-label="Included" /> : <Circle size={18} aria-label="Missing" />}{label}
        </span>)}
      </div>
      {updated.length > 2200 ? <p>Shorten the caption to make room for the tags.</p> :
        <button className="text-button" onClick={() => setCaption(hints.every(hint => hint.done) ? "Front row at sunset." : updated)}>
          {hints.every(hint => hint.done) ? "Reset sample caption" : "Add missing tags"}
        </button>}
    </section>
  </div>;
}
