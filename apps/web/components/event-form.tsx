"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Plus, Sparkle } from "@phosphor-icons/react";
import { TAGS, type Tag } from "@contracts/types";
import { api, type NewCampaign } from "@/lib/api";
import { cents, eur } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { draftTopics } from "@/lib/dot";
import { Dot } from "./dot";
import { bannerFile } from "./event-list";
import { PricesBySize, usePriceGuide } from "./price-tip";
import { draftBudget, MAX_RULES, newDraft, RuleChecks, RuleMoney, RuleName, toRule, type RuleDraft } from "./rule-editor";
import { useAccount } from "./shell";

function dateIn(days: number) {
  const date = new Date(Date.now() + days * 86_400_000);
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

export function EventForm() {
  const router = useRouter();
  const { user } = useAccount();
  const brand = user.displayName.split(" ")[0];
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [audience, setAudience] = useState("");
  const [tags, setTags] = useState<Tag[]>([]);
  const [suggested, setSuggested] = useState<Tag[]>([]);
  const [logo, setLogo] = useState<File>();
  const [preview, setPreview] = useState("");
  const [banner, setBanner] = useState<File>();
  const [bannerPreview, setBannerPreview] = useState("");
  const [brandName, setBrandName] = useState(brand);
  const [rules, setRules] = useState([newDraft(0, brand)]);
  const { busy, message, run } = useAction();
  const guide = usePriceGuide(tags);
  const budget = cents(rules.reduce((sum, rule) => sum + draftBudget(rule), 0));
  // Most events have one rule, so its name and the word "rule" only show up once there are more.
  const several = rules.length > 1;
  const videos = rules.reduce((sum, rule) => sum + (rule.videos || 0), 0);
  const draft = { price: rules.every(r => r.price > 0 && r.videos > 0) ? cents(budget / videos) : 0,
    videos, total: budget, multiple: several };
  const change = (next: RuleDraft) => setRules(old => old.map(rule => rule.key === next.key ? next : rule));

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

  useEffect(() => {
    if (!banner) { setBannerPreview(""); return; }
    const url = URL.createObjectURL(banner);
    setBannerPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [banner]);

  const open = suggested.filter(tag => !tags.includes(tag));
  const toggle = (tag: Tag) => setTags(old => old.includes(tag) ? old.filter(item => item !== tag) : [...old, tag]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim();
    run(async () => {
      if (!logo) throw new Error("Add the brand’s logo.");
      if (!tags.length) throw new Error("Pick at least one tag, so we can suggest influencers.");
      const [first, ...extraRules] = rules.map(rule => toRule(rule, brandName.trim()));
      const maxVideosPerInfluencer = Number(text("perInfluencer"));
      if (maxVideosPerInfluencer > first.maxVideos) throw new Error(`One influencer can’t have more videos than ${several ? `“${first.name}” pays for` : "the whole event"}.`);
      const data: NewCampaign = {
        title: title.trim(), description: description.trim(), websiteUrl: text("website"), tags, maxVideos: first.maxVideos, maxVideosPerInfluencer,
        ...(audience.trim() && { targetAudience: audience.trim() }),
        payoutPerVideoEur: first.payoutPerVideoEur, endsAt: new Date(`${text("ends")}T23:59:59`).toISOString(),
        rules: first.rules, ...(several && { ruleName: first.name, extraRules }),
      };
      const cover = banner && await bannerFile(banner); // before creating, so a broken image stops here
      const created = await api.createCampaign(logo, data);
      // The event exists now. Without its banner it still has a picture, and the brand can change it on the event's page.
      if (cover) await api.setCover(created.id, cover).catch(() => undefined);
      router.push(`/brand/events/${created.id}?tab=influencers&created=1`);
    });
  }

  return <><form className="split" onSubmit={submit}>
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
        <label><span>Banner <small>optional</small></span><input type="file" accept="image/png,image/jpeg,image/webp" onChange={event => setBanner(event.target.files?.[0])} />
          <small>Shown at the top of your event. We pick one if you skip it.</small></label>
        {bannerPreview && <img className="banner-preview" src={bannerPreview} alt="Banner preview" />}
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
        {several ? <div><h2>Rules</h2><p className="muted">Influencers choose one for each video. The video has to pass all of its checks before it’s paid.</p></div>
          : <div><h2>Rules for every video</h2><p className="muted">A video has to pass all of them before it’s paid.</p></div>}
        <label>Brand name<input value={brandName} onChange={event => setBrandName(event.target.value)} required /></label>
        {!several && <RuleChecks draft={rules[0]} onChange={change} logo={preview} />}
      </section>
      {several && rules.map((rule, index) => <section key={rule.key} className="panel stack" aria-label={rule.name || `Rule ${index + 1}`}>
        <div className="between"><h2>{rule.name || `Rule ${index + 1}`}</h2>
          <button type="button" className="text-button" aria-label={`Remove ${rule.name || `rule ${index + 1}`}`} onClick={() => setRules(rules.filter(item => item !== rule))}>Remove</button></div>
        <RuleName draft={rule} onChange={change} />
        <RuleMoney draft={rule} onChange={change} />
        <p className="muted">Budget for this rule: <strong>{eur(draftBudget(rule))}</strong></p>
        <RuleChecks draft={rule} onChange={change} logo={preview} />
      </section>)}
      {rules.length < MAX_RULES && <div className="add-rule">
        <button type="button" className="button" onClick={() => setRules([...rules, newDraft(Math.max(...rules.map(rule => rule.key)) + 1, brand)])}><Plus size={16} aria-hidden />Add another rule</button>
        <p className="muted">For another kind of video, with its own checks and budget.</p>
      </div>}
    </div>

    <section className="panel stack">
      <h2>Budget</h2>
      {several ? <ul className="rule-budgets">{rules.map((rule, index) => <li key={rule.key}>
        <span>{rule.name || `Rule ${index + 1}`} <span className="muted">{rule.videos || 0} × {eur(rule.price || 0)}</span></span><strong>{eur(draftBudget(rule))}</strong>
      </li>)}</ul> : <RuleMoney draft={rules[0]} onChange={change} />}
      <PricesBySize guide={guide} />
      <div className="fields">
        <label>Videos per influencer<input type="number" name="perInfluencer" min={1} defaultValue={1} required /><small>The most each one can be paid for{several && ", for each rule"}.</small></label>
        <label>End date<input type="date" name="ends" min={dateIn(1)} defaultValue={dateIn(14)} required /></label>
      </div>
      <div className="held"><div className="figure"><strong>{eur(budget)}</strong><span>held for payouts</span></div></div>
      <p className="muted">An influencer is paid only when a video passes. Our 10% fee comes out of each paid video. Money you don’t use comes back to you.</p>
      {message && <p className="error" role="alert">{message}</p>}
      <button className="button primary" disabled={busy}>{busy ? "Creating…" : `Create event and hold ${eur(budget)}`}</button>
      <p className="muted">Payments are simulated in this version.</p>
    </section>
  </form>
  <Dot topics={draftTopics(guide, draft)} draft={draft} guide={guide} scope={{ tags: guide?.niche ? [guide.niche] : tags }} />
  </>;
}
