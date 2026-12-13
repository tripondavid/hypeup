"use client";

import { Plus, X } from "@phosphor-icons/react";
import type { NewRule } from "@/lib/api";
import { cents } from "@/lib/format";
import { LogoSizeField } from "./logo-preview";

const list = (value: string) => [...new Set(value.split(/[,\n]/).map(item => item.trim()).filter(Boolean))];
const hashtags = (value: string) => [...new Set(value.split(/[\s,]+/).filter(Boolean).map(tag => `#${tag.replace(/^#+/, "")}`).filter(tag => tag.length > 1))];

// Every check a video can go through, in the order the form offers them.
const CHECKS = {
  logo: "The logo is visible", mentions: "The brand is mentioned", hashtags: "Required hashtags", phrase: "A phrase is said", product: "A product is shown",
  disclosure: "The video says it’s for the campaign", sentiment: "No negative tone about the brand", hate: "No hate speech", competitors: "Competitors stay out",
  views: "Minimum views", engagement: "Minimum engagement",
};
type Check = keyof typeof CHECKS;
const ALL_CHECKS = Object.keys(CHECKS) as Check[];

export const MAX_RULES = 10;

/** A rule while it's being written: the checks a video goes through, how many videos and the price of each. */
export type RuleDraft = {
  key: number;
  name: string;
  videos: number;
  price: number;
  checks: Check[];
  /** What was typed, also for checks that were removed, so adding one back keeps it. */
  values: { minDuration: string; maxDuration: string; logoArea: string; mentions: string; hashtags: string; phrase: string; product: string; competitors: string; minViews: string; minEngagement: string };
};
type Values = RuleDraft["values"];

export const newDraft = (key: number, brand: string): RuleDraft => ({
  key, name: "", videos: 3, price: 100, checks: ["logo", "mentions", "hashtags", "disclosure", "sentiment", "hate"],
  values: { minDuration: "7", maxDuration: "60", logoArea: "2", mentions: "1", hashtags: `#${brand}`, phrase: "", product: "", competitors: "", minViews: "", minEngagement: "" },
});
export const draftBudget = (draft: RuleDraft) => cents((draft.videos || 0) * (draft.price || 0));

export function toRule({ name, videos, price, checks, values }: RuleDraft, brandName: string): NewRule {
  const on = (check: Check) => checks.includes(check);
  const text = (check: Check, field: keyof Values) => on(check) ? values[field].trim() : "";
  const [minDurationSec, maxDurationSec] = [Number(values.minDuration), Number(values.maxDuration)];
  if (minDurationSec > maxDurationSec) throw new Error("The shortest video length can’t be more than the longest.");
  const phrase = text("phrase", "phrase"), product = text("product", "product");
  const minViews = Number(text("views", "minViews")), engagement = Number(text("engagement", "minEngagement"));
  return {
    name: name.trim(), maxVideos: videos, payoutPerVideoEur: cents(price),
    rules: {
      targetBrandName: brandName, minBrandMentions: Number(text("mentions", "mentions")), requireLogoVisibility: on("logo"), minLogoAreaPct: on("logo") ? Number(values.logoArea) : 0,
      blockNegativeSentiment: on("sentiment"), requireCampaignDisclosure: on("disclosure"), bannedCompetitors: list(text("competitors", "competitors")),
      blockHateSpeech: on("hate"), minDurationSec, maxDurationSec, requiredHashtags: hashtags(text("hashtags", "hashtags")),
      ...(phrase && { requiredSpokenPhrase: phrase }), ...(product && { targetProductName: product }),
      ...(minViews && { minViews }), ...(engagement && { minEngagementRatio: engagement / 100 }),
    },
  };
}

type Edit = { draft: RuleDraft; onChange: (draft: RuleDraft) => void };

export const RuleName = ({ draft, onChange }: Edit) => <label>Name<input value={draft.name} onChange={event => onChange({ ...draft, name: event.target.value })}
  placeholder="Short mention, full review…" maxLength={60} required /><small>Influencers see it when they choose what to film.</small></label>;

export const RuleMoney = ({ draft, onChange }: Edit) => <div className="fields">
  <label>Videos<input type="number" min={1} max={500} value={draft.videos || ""} onChange={event => onChange({ ...draft, videos: event.target.valueAsNumber })} required /></label>
  <label>Price per video, €<input type="number" min={1} step="0.01" value={draft.price || ""} onChange={event => onChange({ ...draft, price: event.target.valueAsNumber })} required /></label>
</div>;

/** The checks of one rule. `logo` is the picture shown in the size preview. */
export function RuleChecks({ draft, onChange, logo }: Edit & { logo: string }) {
  const { checks, values } = draft;
  const bind = (field: keyof Values) => ({ value: values[field], onChange: (event: { target: { value: string } }) => onChange({ ...draft, values: { ...values, [field]: event.target.value } }) });
  const setChecks = (next: Check[]) => onChange({ ...draft, checks: next });

  function fields(check: Check) {
    switch (check) {
      case "logo": return <LogoSizeField logo={logo} value={values.logoArea} onChange={logoArea => onChange({ ...draft, values: { ...values, logoArea } })} />;
      case "mentions": return <label>Times, at least<input type="number" min={1} max={20} {...bind("mentions")} required /><small>Counted in the speech and the caption.</small></label>;
      case "hashtags": return <label>Hashtags<input {...bind("hashtags")} placeholder="#VOLT #NightStage" required /><small>Separate several with spaces.</small></label>;
      case "phrase": return <label>Phrase<input {...bind("phrase")} placeholder="Energia e cu VOLT" required /></label>;
      case "product": return <label>Product<input {...bind("product")} placeholder="VOLT Zero can" required /></label>;
      case "competitors": return <label>Competitors<input {...bind("competitors")} required /><small>Separate several with commas.</small></label>;
      case "views": return <label>Views, at least<input type="number" min={1} {...bind("minViews")} required /><small>Checked on the public post.</small></label>;
      case "engagement": return <label>Engagement, at least %<input type="number" min={0.1} max={100} step="0.1" {...bind("minEngagement")} required /><small>Likes and comments compared with views.</small></label>;
    }
  }

  return <>
    <ul className="rule-set">
      <li><h3>Video length</h3><div className="fields">
        <label>Shortest, seconds<input type="number" min={1} max={600} {...bind("minDuration")} required /></label>
        <label>Longest, seconds<input type="number" min={1} max={600} {...bind("maxDuration")} required /></label>
      </div></li>
      {checks.map(check => <li key={check}>
        <div className="between"><h3>{CHECKS[check]}</h3>
          <button type="button" className="text-button" aria-label={`Remove check: ${CHECKS[check]}`} title="Remove" onClick={() => setChecks(checks.filter(item => item !== check))}><X size={16} aria-hidden /></button></div>
        {fields(check)}
      </li>)}
    </ul>
    {checks.length < ALL_CHECKS.length && <fieldset>
      <legend>Add a check</legend>
      <div className="chips">{ALL_CHECKS.filter(check => !checks.includes(check)).map(check => <button key={check} type="button" className="chip suggested" onClick={() => setChecks([...checks, check])}>
        <Plus size={12} aria-hidden />{CHECKS[check]}</button>)}</div>
    </fieldset>}
  </>;
}
