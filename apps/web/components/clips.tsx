"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Broadcast, DownloadSimple, FilmStrip, Play, UploadSimple } from "@phosphor-icons/react";
import type { Campaign, ClipMode, EventClip } from "@contracts/types";
import { api, isMock, serverUrl } from "@/lib/api";
import { clock, day, REASON } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { tiktokLive } from "@/lib/live";
import { clipVideo, dismiss, useJobs, type Job } from "@/lib/processing";
import { LivePanel } from "./live";
import { Badge, VideoPicker, Waiting } from "./ui";

/** Newest footage first, so clips from a running live land on top. Clips of one video keep their ranking. */
function newestFirst(clips: EventClip[]) {
  const batches = new Map<string, EventClip[]>();
  for (const clip of clips) batches.set(clip.footageId, [...batches.get(clip.footageId) ?? [], clip]);
  return [...batches.values()].reverse().flat();
}

export function ClipStudio({ selected }: { selected?: string }) {
  const router = useRouter();
  const { data: events, error, reload } = useLoad(() => api.campaigns(true), "studio");
  if (!events) return <Waiting error={error} retry={reload} />;
  const event = events.find(item => item.id === selected) ?? events.find(item => item.status === "OPEN") ?? events[0];
  return <>
    <div className="page-header">
      <h1>Clip Studio</h1>
      {event && <label className="studio-select">Event
        <select value={event.id} onChange={e => router.replace("/brand/clips?event=" + encodeURIComponent(e.target.value))}>
          {events.map(item => <option key={item.id} value={item.id}>{item.title} · {day(item.endsAt)}</option>)}
        </select>
      </label>}
    </div>
    {event ? <ClipsTab key={event.id} event={event} standalone /> : <section className="panel empty">
      <p>Create an event to start making clips.</p><Link className="button primary" href="/brand/events/new">New event</Link>
    </section>}
  </>;
}

export function ClipsTab({ event, standalone }: { event: Campaign; standalone?: boolean }) {
  const { data: clips, error, reload } = useLoad(() => api.clips(event.id), event.id, 3000);
  const [footage, setFootage] = useState<File>();
  const [mode, setMode] = useState<ClipMode>("HIGHLIGHTS");
  const [source, setSource] = useState<"live" | "upload" | null>(null);
  const { data: tiktok, reload: reloadLive } = useLoad(() => isMock ? Promise.resolve(null) : tiktokLive.status(event.id), event.id, isMock ? 0 : 2000);
  const own = useJobs().filter(job => job.event === event.id);
  const jobs: Job[] = tiktok?.processing ? [...own, { id: 0, event: event.id, name: `TikTok Live, ${tiktok.processing}`, step: "Finding clips in it…" }] : own;
  const working = jobs.filter(job => !job.result).length;
  // A card that goes away makes room for its clips, so fetch them right then.
  useEffect(() => { reload(); }, [working, reload]);
  function submit(change: FormEvent<HTMLFormElement>) {
    change.preventDefault();
    if (!footage) return;
    clipVideo(event.id, footage, mode);
    change.currentTarget.reset();
    setFootage(undefined);
    setSource(null);
  }
  return <div className="studio stack">
    <header className="studio-tools">
      <h2><FilmStrip size={25} weight="duotone" aria-hidden /> {standalone ? event.title : "Clip Studio"}</h2>
      <div className="row">
        {event.status === "OPEN" && <button className="button" aria-expanded={source === "live"}
          onClick={() => setSource(source === "live" ? null : "live")}><Broadcast size={19} aria-hidden /> Connect a live</button>}
        <button className="button primary" aria-expanded={source === "upload"}
          onClick={() => setSource(source === "upload" ? null : "upload")}><UploadSimple size={19} aria-hidden /> Upload recording</button>
      </div>
    </header>
    {event.status === "OPEN" && <LivePanel expanded={source === "live"} event={event} tiktok={tiktok} reload={reloadLive} processing={working > 0} />}
    <form className="panel stack" hidden={source !== "upload"} onSubmit={submit}>
      <h2>Make clips from event footage</h2>
      <VideoPicker label="Event recording" hint="MP4" file={footage} onPick={setFootage} />
      <div className="choice" role="radiogroup" aria-label="What to look for">
        <label><input type="radio" name="mode" checked={mode === "HIGHLIGHTS"} onChange={() => setMode("HIGHLIGHTS")} />Highlights<small>The moments people will share</small></label>
        <label><input type="radio" name="mode" checked={mode === "SPONSOR"} onChange={() => setMode("SPONSOR")} />Sponsor<small>Moments where your logo is on screen</small></label>
      </div>
      <div className="row">
        <button className="button primary" disabled={!footage}>Make clips</button>
        {isMock && <span className="muted">Demo: clips always come from the sample festival video.</span>}
      </div>
    </form>
    {jobs.map(job => <JobCard key={job.id} job={job} />)}
    {!clips ? <Waiting error={error} retry={reload} /> : clips.length
      ? <ClipLibrary clips={newestFirst(clips)} onChange={reload} />
      : !jobs.length && !source && <div className="studio-start">
        <h3>Cut your first highlight</h3>
        <p>Upload an MP4 or try the sample festival video to create vertical clips.</p>
        <button className="button" onClick={() => setSource("upload")}>Choose footage</button>
      </div>}
  </div>;
}

function ClipLibrary({ clips, onChange }: { clips: EventClip[]; onChange: () => void }) {
  const [selected, setSelected] = useState(clips[0].id);
  const current = clips.find(clip => clip.id === selected) ?? clips[0];
  return <div className="clip-library">
    <section className="playlist">
      <h3>Event clips <span>{clips.length}</span></h3>
      <div>{clips.map(clip => <button key={clip.id} aria-pressed={clip === current} onClick={() => setSelected(clip.id)}>
        <Play size={18} weight={clip === current ? "fill" : "regular"} aria-hidden />
        <span>{clip.title}<small>{clock(clip.startSec)}–{clock(clip.endSec)} · {cutFor(clip)}</small></span>
      </button>)}</div>
    </section>
    {/* Keep draft text when switching clips, but mount just one player. */}
    {clips.map(clip => <ClipCard key={clip.id} clip={clip} active={clip === current} editable onChange={onChange} />)}
  </div>;
}

/** Holds the place of clips that are still being made. */
function JobCard({ job: { id, name, step, result } }: { job: Job }) {
  return <article className="panel studio-job">
    <div>{result ? <p role={result.failed ? "alert" : "status"}>{result.text}</p>
      : <p role="status"><span className="spinner" aria-hidden />{step}</p>}</div>
    <div className="stack tight">
      <div className="row"><Badge tone={!result ? "busy" : result.failed ? "bad" : "muted"}>{!result ? "Processing" : result.failed ? "Didn’t work" : "No clips"}</Badge></div>
      <h3 className="file-name">{name}</h3>
    </div>
    {result && <button className="button" onClick={() => dismiss(id)}>OK</button>}
  </article>;
}

/** What the clip was cut for. Phrase, Highlights and Sponsor each cut on their own, so two clips can share a moment. */
function cutFor(clip: EventClip) {
  if (clip.phrase) return `Said “${clip.phrase}”`;
  return clip.mode === "SPONSOR" ? "Sponsor" : "Highlight";
}

/** Titles the ai-worker gives when no AI has looked at the clip. Its reason is then only a placeholder. */
const UNTAGGED = / at \d+:\d\d$/;

export function ClipCard({ clip, active = true, editable = false, onChange }: {
  clip: EventClip; active?: boolean; editable?: boolean; onChange?: () => void;
}) {
  const [hook, setHook] = useState<string>();
  const [showHook, setShowHook] = useState(true);
  const [writing, setWriting] = useState(false);
  const { busy, message, run } = useAction();
  if (!active) return null;
  const text = hook ?? clip.hookText ?? "";
  const changed = text.trim() !== (clip.hookText ?? "");

  function save(event: FormEvent) {
    event.preventDefault();
    run(async () => {
      await api.editClip(clip.id, { hookText: text.trim() });
      await onChange?.();
      setHook(undefined);
      setWriting(false);
    });
  }

  return <article className="panel clip">
    <div className="clip-stage">
      <video src={serverUrl(clip.clipUrl)} controls playsInline preload="metadata" aria-label={clip.title}
        onLoadedMetadata={() => setShowHook(true)} onTimeUpdate={event => setShowHook(event.currentTarget.currentTime < 3)} />
      {/* The ai-worker burns the hook into the file. Offline it is drawn on top instead. */}
      {isMock && showHook && clip.hookText && <span className="hook">{clip.hookText}</span>}
    </div>
    <div className="clip-info stack">
      <div className="row">{!UNTAGGED.test(clip.title) && <Badge tone={clip.reasonTag === "SPONSOR_VISIBLE" ? "good" : "muted"}>{REASON[clip.reasonTag]}</Badge>}<span className="muted">{clock(clip.startSec)}–{clock(clip.endSec)} · {cutFor(clip)}</span></div>
      <h3>{clip.title}</h3>
      {clip.reason && <p className="muted">{clip.reason}</p>}
      {editable && (!writing && !clip.hookText
        ? <button className="button" onClick={() => setWriting(true)}>Add text to the video</button>
        : <form className="stack tight" onSubmit={save}>
          <label>Text in the first seconds
            <input value={text} disabled={busy} maxLength={60} onChange={event => setHook(event.target.value)} placeholder="Leave empty for no text" />
          </label>
          {changed && <button className="button" disabled={busy}>{busy ? "Rendering…" : "Save"}</button>}
          {message && <p className="error" role="alert">{message}</p>}
        </form>)}
      <a className="button primary" href={serverUrl(clip.clipUrl)} download><DownloadSimple size={18} aria-hidden />Download</a>
    </div>
  </article>;
}
