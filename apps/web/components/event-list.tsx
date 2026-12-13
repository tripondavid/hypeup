"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, ArrowUpRight, CalendarBlank, FilmStrip, MagnifyingGlass, Sparkle } from "@phosphor-icons/react";
import type { Campaign, Tag } from "@contracts/types";
import { api } from "@/lib/api";
import { eventRules } from "@/lib/event-rules";
import { day, eur } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { earnings } from "@/lib/payouts";
import { Badge, Dialog, EventLogo, useMedia } from "./ui";

// Until the brand adds its own banner, choose an editorial cover by subject and keep it stable during filtering.
function cover(event: Campaign) {
  const subject = event.tags[0];
  if (["festival", "nightlife", "music", "concerts", "students"].includes(subject)) {
    const music = ["lasers", "dj", "stage", "nightlife", "fairground"];
    const hash = Array.from(event.id).reduce((sum, char) => sum + char.charCodeAt(0), 0);
    return music[hash % music.length];
  }
  if (subject === "fitness" || subject === "sports") return "sports";
  if (subject === "gaming" || subject === "tech") return "gaming";
  if (subject === "food") return "food";
  if (subject === "fashion" || subject === "beauty") return "nightlife";
  if (subject === "travel") return "fairground";
  return "wave";
}

const choices = ["lasers", "dj", "stage", "nightlife", "fairground", "sports", "gaming", "food", "wave"];
/** The event's banner: the brand's own, or one that fits the event's subject. */
export function EventCover({ event, className, eager = false }: { event: Campaign; className: string; eager?: boolean }) {
  const own = useMedia(event.coverUrl ?? "");
  return <img className={className} src={(event.coverUrl && own) || `/${cover(event)}.webp`} loading={eager ? "eager" : "lazy"} alt="" />;
}

export function ChangeCover({ event, onDone }: { event: Campaign; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="button" onClick={() => setOpen(true)}>Change banner</button>
    {open && <CoverPicker event={event} onClose={() => setOpen(false)} onDone={onDone} />}
  </>;
}

/** A smaller copy of the image: photos from a phone are several MB. */
export async function bannerFile(file: File) {
  const image = await createImageBitmap(file).catch(() => { throw new Error("Choose a readable JPG, PNG or WebP image."); });
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
  canvas.width = Math.max(1, Math.round(image.width * scale));
  canvas.height = Math.max(1, Math.round(image.height * scale));
  canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  const blob = await new Promise<Blob | null>(done => canvas.toBlob(done, "image/webp", 0.85));
  if (!blob) throw new Error("This image couldn’t be prepared. Try another one.");
  return new File([blob], "banner.webp", { type: blob.type });
}

function CoverPicker({ event, onClose, onDone }: { event: Campaign; onClose: () => void; onDone: () => void }) {
  const [picked, setPicked] = useState<{ file: File; url: string; preset?: string }>();
  const { busy, message, run } = useAction();
  useEffect(() => () => { if (picked) URL.revokeObjectURL(picked.url); }, [picked]);
  const pick = (load: () => Promise<File>, preset?: string) => run(async () => {
    const file = await bannerFile(await load());
    setPicked({ file, url: URL.createObjectURL(file), preset });
  });
  return <Dialog title="Event banner" onClose={onClose}>
    {picked ? <img className="cover-preview" src={picked.url} alt="Selected banner" /> : <EventCover event={event} className="cover-preview" eager />}
    <label>Upload your own<input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy}
      onChange={change => { const file = change.target.files?.[0]; if (file) pick(async () => file); }} /><small>A wide photo works best.</small></label>
    <p className="muted">Or use one of ours:</p>
    <div className="cover-grid">{choices.map(name => <button key={name} type="button" aria-label={name} aria-pressed={picked?.preset === name} disabled={busy}
      onClick={() => pick(async () => new File([await (await fetch(`/${name}.webp`)).blob()], `${name}.webp`), name)}>
      <img src={`/${name}.webp`} alt="" />
    </button>)}</div>
    {message && <p className="error" role="alert">{message}</p>}
    <div className="row"><button className="button primary" disabled={!picked || busy} onClick={() => run(async () => { await api.setCover(event.id, picked!.file); onDone(); onClose(); })}>{busy ? "One moment…" : "Save banner"}</button>
      <button className="button" onClick={onClose}>Cancel</button></div>
  </Dialog>;
}

const commonTags = (event: Campaign, interests: Tag[]) => event.tags.filter(tag => interests.includes(tag));
/** The most an event pays for one video. */
const bestPrice = (event: Campaign) => Math.max(...eventRules(event).map(rule => rule.payoutPerVideoEur));

const brandFilters = ["All events", "Open", "Ended"];
const creatorFilters = ["All events", "My interests"];

export function EventList({ events, interests, counts }: { events: Campaign[]; interests?: Tag[]; counts?: Map<string, number> }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("All events");
  const [order, setOrder] = useState("Best match");
  const filters = interests ? creatorFilters : brandFilters;
  const search = query.trim().toLowerCase();
  const visible = events.filter(event => {
    if (filter === "Open" && event.status !== "OPEN") return false;
    if (filter === "Ended" && event.status === "OPEN") return false;
    if (filter === "My interests" && !event.tags.some(tag => interests?.includes(tag))) return false;
    return [event.title, event.orgName, ...event.tags].some(field => field.toLowerCase().includes(search));
  });
  if (interests) visible.sort((a, b) => {
    if (order === "Highest payout") return bestPrice(b) - bestPrice(a);
    if (order === "Ending soon") return Date.parse(a.endsAt) - Date.parse(b.endsAt);
    return commonTags(b, interests).length - commonTags(a, interests).length;
  });

  return <section className="event-list" aria-label="Event directory">
    <div className="event-tools">
      <div className="tabs" role="group" aria-label="Filter events">
        {filters.map(label => <button key={label} type="button" aria-pressed={filter === label}
          onClick={() => setFilter(label)}>{label}</button>)}
      </div>
      {interests && <select aria-label="Sort events" value={order} onChange={event => setOrder(event.target.value)}>
        <option>Best match</option><option>Highest payout</option><option>Ending soon</option>
      </select>}
      <label className="event-search">
        <MagnifyingGlass size={18} aria-hidden />
        <input type="search" aria-label="Search events" placeholder="Search events or tags"
          value={query} onChange={event => setQuery(event.target.value)} />
      </label>
    </div>
    <p className="sr-only" role="status">{visible.length} events found</p>
    {visible.length ? <div className={interests ? "discovery" : "panel brand-list"}>
      {visible.map((event, index) => interests
        ? <CreatorCard key={event.id} event={event} interests={interests} featured={index === 0} />
        : <BrandRow key={event.id} event={event} submissions={counts?.get(event.id)} />)}
    </div> : <div className="panel empty">
      <p>No events match these filters.</p>
      <button className="text-button" onClick={() => { setQuery(""); setFilter("All events"); }}>Show all events</button>
    </div>}
  </section>;
}

function BrandRow({ event, submissions }: { event: Campaign; submissions?: number }) {
  const open = event.status === "OPEN";
  return <div className="brand-row">
    <EventCover event={event} className="row-cover" />
    <Link className="event-name" href={`/brand/events/${event.id}`}>
      <h2>{event.title}</h2>
      <span className="muted">Created {day(event.createdAt)} · {open ? "Until" : "Ended"} {day(event.endsAt)}</span>
      <span className="muted">{submissions ?? "—"} {submissions === 1 ? "submission" : "submissions"}</span>
    </Link>
    <Badge tone={open ? "good" : "muted"}>{open ? "Open" : "Ended"}</Badge>
    <div className="event-budget">
      <strong>{eur(event.escrowRemainingEur)} held</strong>
      <span className="muted">of {eur(event.budgetEur)}</span>
    </div>
    <Link className="studio-link" aria-label={`Clip Studio for ${event.title}`} href={`/brand/clips?event=${event.id}`}>
      <FilmStrip size={18} aria-hidden /> Clips
    </Link>
  </div>;
}

function CreatorCard({ event, interests, featured }: { event: Campaign; interests: Tag[]; featured: boolean }) {
  const price = bestPrice(event), several = Boolean(event.extraRules?.length);
  const { fee, net } = earnings(price);
  const matches = commonTags(event, interests);
  return <Link className={featured ? "event-card featured" : "event-card"} href={`/influencer/events/${event.id}`}>
    <EventCover event={event} className="event-art" eager={featured} />
    <div className="card-content">
      <div className="card-brand"><EventLogo event={event} />{event.orgName}</div>
      <h2>{event.title}</h2>
      <p className="clamp">{event.description}</p>
      <div className="event-tags">
        {matches.length > 0 && <span className="match"><Sparkle weight="fill" aria-hidden /> Matches {matches.join(", ")}</span>}
        {event.tags.filter(tag => !matches.includes(tag)).map(tag => <span key={tag}>{tag}</span>)}
      </div>
      <div className="event-footer">
        <div>{several && "Up to "}<strong>{eur(net)}</strong> est. take-home per video<br />{eur(price)} gross − {eur(fee)} fee</div>
        <span><CalendarBlank size={16} aria-hidden /> Until {day(event.endsAt)}</span>
        {featured ? <span className="button">View brief <ArrowRight size={17} aria-hidden /></span> : <ArrowUpRight size={19} aria-hidden />}
      </div>
    </div>
  </Link>;
}
