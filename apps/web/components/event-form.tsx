"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Plus, Sparkle, X } from "@phosphor-icons/react";
import { TAGS, type Tag } from "@contracts/types";
import { api, type NewCampaign } from "@/lib/api";
import { cents, eur } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { LogoPreview } from "./logo-preview";
import { useAccount } from "./shell";

const list = (value: string) => [...new Set(value.split(/[,\n]/).map(item => item.trim()).filter(Boolean))];
const hashtags = (value: string) => [...new Set(value.split(/[\s,]+/).filter(Boolean).map(tag => `#${tag.replace(/^#+/, "")}`).filter(tag => tag.length > 1))];
function dateIn(days: number) {
  const date = new Date(Date.now() + days * 86_400_000);
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

// Every kind of rule the checks support, in the order the form offers them.
const RULES = {
  logo: "The logo is visible", mentions: "The brand is mentioned", hashtags: "Required hashtags", phrase: "A phrase is said", product: "A product is shown",
  disclosure: "The video says it’s for the campaign", sentiment: "No negative tone about the brand", hate: "No hate speech", competitors: "Competitors stay out",
  views: "Minimum views", engagement: "Minimum engagement",
};
type Rule = keyof typeof RULES;
const ALL_RULES = Object.keys(RULES) as Rule[];

export function EventForm() {
  const router = useRouter();
  const { user } = useAccount();
  const brand = user.displayName.split(" ")[0];
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [audience, setAudience] = useState("");
  const [tags, setTags] = useState<Tag[]>([]);
  const [suggested, setSuggested] = useState<Tag[]>([]);
  const [videos, setVideos] = useState(3);
  const [price, setPrice] = useState(100);
  const [logo, setLogo] = useState<File>();
  const [preview, setPreview] = useState("");
  const [rules, setRules] = useState<Rule[]>(["logo", "mentions", "hashtags", "disclosure", "sentiment", "hate"]);
  const [logoArea, setLogoArea] = useState(2);
  const { busy, message, run } = useAction();
  const budget = cents((videos || 0) * (price || 0));

  // Suggestions follow the text, once the brand pauses typing. Failing to suggest never blocks the form.
  useEffect(() => {
    if ((title + description).trim().length < 8) { setSuggested([]); return; }
    let stopped = false;
    const timer = setTimeout(() => api.suggestTags({ title, description, targetAudience: audience || undefined })
      .then(found => { if (!stopped) setSuggested(found); }, () => undefined), 600);
    return () => { stopped = true; clearTimeout(timer); };
  }, [title, description, audience]);
  useEffect(() => {
    if (!logo) { setPreview(""); return; }
    const url = URL.createObjectURL(logo);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [logo]);

  const open = suggested.filter(tag => !tags.includes(tag));
  const toggle = (tag: Tag) => setTags(old => old.includes(tag) ? old.filter(item => item !== tag) : [...old, tag]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim();
    const on = (rule: Rule) => rules.includes(rule);
    const optional = (name: string) => text(name) ? Number(text(name)) : undefined;
    run(async () => {
      if (!logo) throw new Error("Add the brand’s logo.");
      if (!tags.length) throw new Error("Pick at least one tag, so we can suggest influencers.");
      const [minDurationSec, maxDurationSec] = [Number(text("minDuration")), Number(text("maxDuration"))];
      if (minDurationSec > maxDurationSec) throw new Error("The shortest video length can’t be more than the longest.");
      const maxVideosPerInfluencer = Number(text("perInfluencer"));
      if (maxVideosPerInfluencer > videos) throw new Error("One influencer can’t have more videos than the whole event.");
      const engagement = optional("minEngagement");
      const data: NewCampaign = {
        title: title.trim(), description: description.trim(), websiteUrl: text("website"), tags, maxVideos: videos, maxVideosPerInfluencer,
        ...(audience.trim() && { targetAudience: audience.trim() }),
        payoutPerVideoEur: cents(price), endsAt: new Date(`${text("ends")}T23:59:59`).toISOString(),
        rules: {
          targetBrandName: text("brandName"), minBrandMentions: Number(text("mentions")), requireLogoVisibility: on("logo"), minLogoAreaPct: on("logo") ? logoArea : 0,
          blockNegativeSentiment: on("sentiment"), requireCampaignDisclosure: on("disclosure"), bannedCompetitors: list(text("competitors")),
          blockHateSpeech: on("hate"), minDurationSec, maxDurationSec, requiredHashtags: hashtags(text("hashtags")),
          ...(text("phrase") && { requiredSpokenPhrase: text("phrase") }), ...(text("product") && { targetProductName: text("product") }),
          ...(optional("minViews") && { minViews: optional("minViews") }), ...(engagement && { minEngagementRatio: engagement / 100 }),
        },
      };
      const created = await api.createCampaign(logo, data);
      router.push(`/brand/events/${created.id}?tab=influencers&created=1`);
    });
  }

  function fields(rule: Rule) {
    switch (rule) {
      case "logo": return <>
        <div className="size">
          <input type="range" aria-label="Logo size" min={0.5} max={30} step={0.5} value={logoArea || 0} onChange={event => setLogoArea(event.target.valueAsNumber)} />
          <label><span className="sr-only">Logo size, % of the screen</span><input type="number" min={0.1} max={100} step={0.1} value={logoArea || ""} onChange={event => setLogoArea(event.target.valueAsNumber)} required /></label>
          <span className="muted">% of the screen</span>
        </div>
        <LogoPreview areaPct={logoArea || 0} logo={preview} />
      </>;
      case "mentions": return <label>Times, at least<input type="number" name="mentions" min={1} max={20} defaultValue={1} required /><small>Counted in the speech and the caption.</small></label>;
      case "hashtags": return <label>Hashtags<input name="hashtags" defaultValue={`#${brand}`} placeholder="#VOLT #NightStage" required /><small>Separate several with spaces.</small></label>;
      case "phrase": return <label>Phrase<input name="phrase" placeholder="Energia e cu VOLT" required /></label>;
      case "product": return <label>Product<input name="product" placeholder="VOLT Zero can" required /></label>;
      case "competitors": return <label>Competitors<input name="competitors" required /><small>Separate several with commas.</small></label>;
      case "views": return <label>Views, at least<input type="number" name="minViews" min={1} required /><small>Checked on the public post.</small></label>;
      case "engagement": return <label>Engagement, at least %<input type="number" name="minEngagement" min={0.1} max={100} step="0.1" required /><small>Likes and comments compared with views.</small></label>;
    }
  }

  return <form className="split" onSubmit={submit}>
    <div className="stack">
      <section className="panel stack">
        <h2>The event</h2>
        <label>Title<input value={title} onChange={event => setTitle(event.target.value)} placeholder="VOLT Night Stage" maxLength={80} required /></label>
        <label>Description<textarea rows={4} value={description} onChange={event => setDescription(event.target.value)} maxLength={2000} required
          placeholder="What happens at the event, and what should influencers film?" /></label>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          {preview && <span className="event-logo"><img src={preview} alt="Logo preview" /></span>}
          <label style={{ flex: 1 }}>Brand logo<input type="file" accept="image/png,image/jpeg,image/webp" required onChange={event => setLogo(event.target.files?.[0])} />
            <small>Videos are checked against this image.</small></label>
        </div>
        <div className="fields">
          <label>Website<input type="url" name="website" defaultValue="https://volt.example" required /></label>
          <label><span>Target audience <small>optional</small></span><input value={audience} onChange={event => setAudience(event.target.value)} placeholder="Students in Bucharest, 18–25" /></label>
        </div>
        <fieldset>
          <legend>Tags</legend>
          {open.length > 0 && <div className="chips">
            <span className="chip" style={{ border: 0, paddingInline: 0 }}><Sparkle size={15} aria-hidden /> Suggested</span>
            {open.map(tag => <button key={tag} type="button" className="chip suggested" onClick={() => toggle(tag)}><Plus size={12} aria-hidden />{tag}</button>)}
            {open.length > 1 && <button type="button" className="text-button" onClick={() => setTags([...tags, ...open])}>Add all</button>}
          </div>}
          <div className="chips">{TAGS.map(tag => <button key={tag} type="button" className="chip" aria-pressed={tags.includes(tag)} onClick={() => toggle(tag)}>{tag}</button>)}</div>
        </fieldset>
      </section>

      <section className="panel stack">
        <div><h2>Rules for every video</h2><p className="muted">A video has to pass all of them before it’s paid.</p></div>
        <label>Brand name<input name="brandName" defaultValue={brand} required /></label>
        <ul className="rule-set">
          <li><h3>Video length</h3><div className="fields">
            <label>Shortest, seconds<input type="number" name="minDuration" min={1} max={600} defaultValue={7} required /></label>
            <label>Longest, seconds<input type="number" name="maxDuration" min={1} max={600} defaultValue={60} required /></label>
          </div></li>
          {rules.map(rule => <li key={rule}>
            <div className="between"><h3>{RULES[rule]}</h3>
              <button type="button" className="text-button" aria-label={`Remove rule: ${RULES[rule]}`} title="Remove" onClick={() => setRules(rules.filter(item => item !== rule))}><X size={16} aria-hidden /></button></div>
            {fields(rule)}
          </li>)}
        </ul>
        {rules.length < ALL_RULES.length && <fieldset>
          <legend>Add a rule</legend>
          <div className="chips">{ALL_RULES.filter(rule => !rules.includes(rule)).map(rule => <button key={rule} type="button" className="chip suggested" onClick={() => setRules([...rules, rule])}>
            <Plus size={12} aria-hidden />{RULES[rule]}</button>)}</div>
        </fieldset>}
      </section>
    </div>

    <section className="panel stack">
      <h2>Budget</h2>
      <div className="fields">
        <label>Videos<input type="number" min={1} max={500} value={videos || ""} onChange={event => setVideos(event.target.valueAsNumber)} required /></label>
        <label>Price per video, €<input type="number" min={1} step="0.01" value={price || ""} onChange={event => setPrice(event.target.valueAsNumber)} required /></label>
      </div>
      <div className="fields">
        <label>Videos per influencer<input type="number" name="perInfluencer" min={1} defaultValue={1} required /></label>
        <label>End date<input type="date" name="ends" min={dateIn(1)} defaultValue={dateIn(14)} required /></label>
      </div>
      <div className="held"><div className="figure"><strong>{eur(budget)}</strong><span>held for payouts</span></div></div>
      <p className="muted">An influencer is paid only when a video passes. Our 10% fee comes out of each paid video. Money you don’t use comes back to you.</p>
      {message && <p className="error" role="alert">{message}</p>}
      <button className="button primary" disabled={busy}>{busy ? "Creating…" : `Create event and hold ${eur(budget)}`}</button>
      <p className="muted">Payments are simulated in this version.</p>
    </section>
  </form>;
}
