"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, ArrowUpRight, CalendarBlank, FilmStrip, MagnifyingGlass, Sparkle } from "@phosphor-icons/react";
import type { Campaign, Tag } from "@contracts/types";
import { day, eur } from "@/lib/format";
import { earnings } from "@/lib/payouts";
import { Badge, Dialog, EventLogo } from "./ui";

// Campaigns supply a logo, so choose an editorial cover by subject and keep it stable during filtering.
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
const coverKey = (event: Campaign) => "hypeup-cover:" + event.id + ":" + event.createdAt;

function useCover(event: Campaign) {
  const key = coverKey(event);
  const [custom, setCustom] = useState<string | null>(null);
  useEffect(() => {
    function refresh() {
      try { setCustom(localStorage.getItem(key)); } catch { setCustom(null); }
    }
    refresh();
    window.addEventListener("storage", refresh);
    return () => window.removeEventListener("storage", refresh);
  }, [key]);
  return custom || "/" + cover(event) + ".webp";
}

export function ChangeCover({ event }: { event: Campaign }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="button" onClick={() => setOpen(true)}>Change cover</button>
    {open && <CoverPicker event={event} onClose={() => setOpen(false)} />}
  </>;
}

function CoverPicker({ event, onClose }: { event: Campaign; onClose: () => void }) {
  const current = useCover(event);
  const [picked, setPicked] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function upload(file: File) {
    setBusy(true);
    setError("");
    try {
      const image = await createImageBitmap(file);
      const canvas = document.createElement("canvas");
      const scale = Math.min(1, 960 / Math.max(image.width, image.height));
      canvas.width = Math.max(1, Math.round(image.width * scale));
      canvas.height = Math.max(1, Math.round(image.height * scale));
      canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
      image.close();
      setPicked(canvas.toDataURL("image/webp", 0.8));
    } catch { setError("Choose a readable JPG, PNG or WebP image."); }
    finally { setBusy(false); }
  }
  function save() {
    try {
      localStorage.setItem(coverKey(event), picked);
      onClose();
    } catch { setError("Couldn’t save the cover. Check your browser storage or choose a preset."); }
  }
  return <Dialog title="Event cover" onClose={onClose}>
    <img className="cover-preview" src={picked || current} alt="Selected cover" />
    <div className="cover-grid">{choices.map(name => <button key={name} aria-label={name}
      aria-pressed={(picked || current) === "/" + name + ".webp"} disabled={busy}
      onClick={() => { setPicked("/" + name + ".webp"); setError(""); }}>
      <img src={"/" + name + ".webp"} alt="" />
    </button>)}</div>
    <label>Or upload a photo<input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy}
      onChange={e => { if (e.target.files?.[0]) upload(e.target.files[0]); }} /></label>
    <p className="muted">Saved in this browser only. Both accounts here will see this cover.</p>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="row"><button className="button primary" disabled={!picked || busy} onClick={save}>Save cover</button>
      <button className="button" onClick={onClose}>Cancel</button></div>
  </Dialog>;
}

const commonTags = (event: Campaign, interests: Tag[]) => event.tags.filter(tag => interests.includes(tag));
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
    if (order === "Highest payout") return b.payoutPerVideoEur - a.payoutPerVideoEur;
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
    <img className="row-cover" src={useCover(event)} loading="lazy" alt="" />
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
  const { fee, net } = earnings(event.payoutPerVideoEur);
  const matches = commonTags(event, interests);
  return <Link className={featured ? "event-card featured" : "event-card"} href={`/influencer/events/${event.id}`}>
    <img className="event-art" src={useCover(event)} loading={featured ? "eager" : "lazy"} alt="" />
    <div className="card-content">
      <div className="card-brand"><EventLogo event={event} />{event.orgName}</div>
      <h2>{event.title}</h2>
      <p className="clamp">{event.description}</p>
      <div className="event-tags">
        {matches.length > 0 && <span className="match"><Sparkle weight="fill" aria-hidden /> Matches {matches.join(", ")}</span>}
        {event.tags.filter(tag => !matches.includes(tag)).map(tag => <span key={tag}>{tag}</span>)}
      </div>
      <div className="event-footer">
        <div><strong>{eur(net)}</strong> est. take-home per video<br />{eur(event.payoutPerVideoEur)} gross − {eur(fee)} fee</div>
        <span><CalendarBlank size={16} aria-hidden /> Until {day(event.endsAt)}</span>
        {featured ? <span className="button">View brief <ArrowRight size={17} aria-hidden /></span> : <ArrowUpRight size={19} aria-hidden />}
      </div>
    </div>
  </Link>;
}
