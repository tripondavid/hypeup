"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Broadcast, DownloadSimple, Eye, FilmStrip, Globe, LockSimple, Pause, Play,
  Sparkle, Trash, UploadSimple, Warning,
} from "@phosphor-icons/react";
import type {
  AspectRatio, Campaign, ClipMode, ClipVisibility, EventClip, Footage,
} from "@contracts/types";
import { api, isMock, serverUrl } from "@/lib/api";
import { groupBySearch } from "@/lib/clip-groups";
import { errorText } from "@/lib/errors";
import { clock, day, REASON } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { isActive, tiktokLive, useCamera, type Wanted } from "@/lib/live";
import { clipVideo, dismiss, useJobs, type Job } from "@/lib/processing";
import type { Span } from "@/lib/timeline";
import { aggregateDetectedBrands, clamp } from "@/lib/xray";
import { ClipTimeline } from "./clip-timeline";
import { LivePanel } from "./live";
import { Badge, Dialog, useMedia, VideoPicker, Waiting } from "./ui";
import { XRayVideoPlayer } from "./xray-player";
import { ExportMenu } from "./export-menu";

const ASPECT_OPTIONS: AspectRatio[] = ["9:16", "1:1", "16:9"];

/** Newest footage first, with clips in their original order within each batch. */
function newestFirst(clips: EventClip[]) {
  const batches = new Map<string, EventClip[]>();
  for (const clip of clips) {
    const batch = batches.get(clip.footageId);
    if (batch) batch.push(clip);
    else batches.set(clip.footageId, [clip]);
  }
  return [...batches.values()].reverse().flat();
}

/** What the clip was cut for. Phrase, Highlights and Sponsor each cut on their own, so two clips can share a moment. */
function cutFor(clip: EventClip) {
  if (clip.phrase) return `Said “${clip.phrase}”`;
  return clip.mode === "SPONSOR" ? "Sponsor" : "Highlight";
}

/** Titles the ai-worker gives when no AI has looked at the clip. */
const UNTAGGED = / at \d+:\d\d$/;

function clipHasCompetitor(clip: EventClip) {
  return Boolean(clip.trackedBoxes?.some(sample => sample.detections.some(d => d.isCompetitor)));
}

function clipStatusBadge(clip: EventClip): { tone: "good" | "bad" | "wait" | "busy" | "muted"; label: string } | null {
  switch (clip.status) {
    case "ANALYZING": return { tone: "busy", label: "Analyzing" };
    case "RENDERING": return { tone: "busy", label: "Rendering" };
    case "FAILED": return { tone: "bad", label: "Failed" };
    default: return null;
  }
}

function RecordingTile({ footage, name, clips, open, onOpen }: { footage: Footage; name: string; clips: number; open: boolean; onOpen: () => void }) {
  const source = useMedia(footage.videoUrl);
  return <button type="button" className="recording" aria-pressed={open} onClick={onOpen}>
    {/* #t shows a frame from inside the recording: the first one is often black. */}
    <video src={source ? `${source}#t=${Math.min(2, footage.durationSec / 2)}` : undefined} preload="metadata" muted playsInline tabIndex={-1} aria-hidden />
    <span><strong>{name}</strong><small>{clock(footage.durationSec)} · {clips} {clips === 1 ? "clip" : "clips"}</small></span>
    {open && <em>Open</em>}
  </button>;
}

/** While the AI works on a clip, its file is still the old cut, or the whole recording for a new one. */
const isBusy = (clip: EventClip) => clip.status === "ANALYZING" || clip.status === "RENDERING";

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
  const [pollMs, setPollMs] = useState(0);
  const { data: clips, error, reload, update } = useLoad(() => api.clips(event.id), `${event.id}:clips`, pollMs);
  const { data: footageList = [], reload: reloadFootage } = useLoad(() => api.footage(event.id), `${event.id}:footage`, 0);

  const [uploadFile, setUploadFile] = useState<File>();
  const [mode, setMode] = useState<ClipMode>("HIGHLIGHTS");
  const [uploadAspect, setUploadAspect] = useState<AspectRatio>("9:16");
  const [maxClips, setMaxClips] = useState(3);
  const [sourceDrawer, setSourceDrawer] = useState<"live" | "upload" | null>(null);
  const [connectingTikTok, setConnectingTikTok] = useState(false);

  const { data: tiktok, reload: reloadLive } = useLoad(
    () => isMock ? Promise.resolve(null) : tiktokLive.status(event.id),
    `${event.id}:live`,
    isMock ? 0 : 2500,
  );

  const showSavedClips = useCallback((saved: EventClip[]) => {
    const batch = saved[0];
    if (!batch) return;
    update(current => [
      ...(current ?? []).filter(clip => clip.footageId !== batch.footageId || clip.mode !== batch.mode || clip.origin === "MANUAL"),
      ...saved,
    ]);
  }, [update]);

  const camera = useCamera(event.id, showSavedClips);
  const liveActive = connectingTikTok || isActive(tiktok) || isActive(camera.status);
  const own = useJobs().filter(job => job.event === event.id);
  const jobs: Job[] = tiktok?.processing
    ? [...own, { id: 0, event: event.id, name: `TikTok Live, ${tiktok.processing}`, step: "Finding clips in it…" }]
    : own;
  const working = jobs.filter(job => !job.result).length;
  const ready = useMemo(() => newestFirst(clips ?? []), [clips]);
  const hasPendingClips = ready.some(isBusy);

  // Smart polling: poll every 1.5s ONLY while any clip is analyzing/rendering or live/upload jobs are active.
  useEffect(() => {
    const next = (hasPendingClips || working > 0 || liveActive) ? 1500 : 0;
    setPollMs(prev => prev === next ? prev : next);
  }, [hasPendingClips, working, liveActive]);

  const clipsFromLive = (tiktok?.clips ?? 0) + (tiktok?.samples ?? 0) + (camera.status?.clips ?? 0) + (camera.status?.samples ?? 0);
  useEffect(() => {
    reload();
    reloadFootage();
  }, [working, liveActive, clipsFromLive, reload, reloadFootage]);

  // Selection & workbench state
  // Empty follows the newest recording that has clips, so the clips of a new recording open by themselves.
  const [activeFootageId, setActiveFootageId] = useState<string>("");
  // The recordings there were when an upload or a live started. Their clips stay out of the way until new ones arrive.
  const [earlier, setEarlier] = useState<Set<string> | null>(null);
  const [liveRan, setLiveRan] = useState(false);
  const [selectedClipId, setSelectedClipId] = useState<string>("");
  const [viewMode, setViewMode] = useState<"source" | "clip">("clip");
  const [xrayEnabled, setXrayEnabled] = useState(true);
  const [playing, setPlaying] = useState(false);
  const [playerTime, setPlayerTime] = useState(0);
  const [pendingSeekSec, setPendingSeekSec] = useState<number | null>(null);
  const [deletingClip, setDeletingClip] = useState<EventClip | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const selectedFootage: Footage | undefined = useMemo(() => {
    if (!footageList.length) return undefined;
    return footageList.find(f => f.id === activeFootageId) 
      ?? footageList.find(f => ready.some(clip => clip.footageId === f.id))
      ?? footageList[0];
  }, [footageList, activeFootageId, ready]);

  const binGroups = useMemo(() => {
    return groupBySearch(selectedFootage ? ready.filter(c => c.footageId === selectedFootage.id) : ready);
  }, [ready, selectedFootage]);
  const binClips = useMemo(() => binGroups.flatMap(group => group.clips), [binGroups]);

  const selectedClip: EventClip | undefined = useMemo(() => {
    // Until the recordings load, the groups mix all of them: take the newest clip, which is in the newest recording.
    if (!selectedFootage) return ready.find(c => c.id === selectedClipId) ?? ready[0];
    return binClips.find(c => c.id === selectedClipId) ?? binClips[0];
  }, [ready, binClips, selectedClipId, selectedFootage]);

  useEffect(() => {
    if (selectedClip && selectedClip.id !== selectedClipId) {
      setSelectedClipId(selectedClip.id);
      setViewMode("clip");
      setPlayerTime(0);
      if ((selectedClip.trackedBoxes?.length ?? 0) > 0) setXrayEnabled(true);
    }
  }, [selectedClip, selectedClipId]);

  // Fall back to clip view if no source footage URL is available for the selected clip.
  const clipFootage = useMemo(() => {
    if (!selectedClip) return selectedFootage;
    return footageList.find(f => f.id === selectedClip.footageId) ?? selectedFootage;
  }, [footageList, selectedClip, selectedFootage]);

  useEffect(() => {
    if (viewMode === "source" && !clipFootage) setViewMode("clip");
  }, [viewMode, clipFootage]);

  function startNewRecording() {
    setEarlier(new Set([...footageList.map(f => f.id), ...ready.map(clip => clip.footageId)]));
    setActiveFootageId("");
  }
  const latestStart = useRef(startNewRecording);
  latestStart.current = startNewRecording;
  useEffect(() => {
    if (!liveActive) return;
    setLiveRan(true);
    latestStart.current();
  }, [liveActive]);

  const waitingForNew = earlier !== null && (working > 0 || liveActive) && !ready.some(clip => !earlier.has(clip.footageId));
  const choosingNew = sourceDrawer === "upload" || (sourceDrawer === "live" && !liveActive && !liveRan);
  function toggleDrawer(drawer: "live" | "upload") {
    setLiveRan(false);
    setSourceDrawer(sourceDrawer === drawer ? null : drawer);
  }

  // The title being edited follows the selected clip
  const [titleDraft, setTitleDraft] = useState("");

  useEffect(() => {
    if (!selectedClip) return;
    setTitleDraft(selectedClip.title);
  }, [selectedClip?.id, selectedClip?.title]);

  // Apply deferred seek after switching viewMode or clip source.
  useEffect(() => {
    if (pendingSeekSec === null) return;
    const video = videoRef.current;
    if (!video) return;
    const apply = () => {
      try { video.currentTime = Math.max(0, pendingSeekSec); } catch { /* wait for metadata */ }
      setPendingSeekSec(null);
    };
    if (video.readyState >= 1) apply();
    else {
      video.addEventListener("loadedmetadata", apply, { once: true });
      return () => video.removeEventListener("loadedmetadata", apply);
    }
  }, [pendingSeekSec, viewMode, selectedClip?.id, selectedClip?.clipUrl]);

  const seek = useCallback((view: "source" | "clip", sec: number) => {
    const target = Math.max(0, sec);
    setPlayerTime(target);
    if (view === viewMode && videoRef.current && videoRef.current.readyState >= 1) {
      videoRef.current.currentTime = target;
    } else {
      setViewMode(view);
      setPendingSeekSec(target);
    }
  }, [viewMode]);

  /** Shows a moment of the full recording. */
  const seekToSourceSec = useCallback((sec: number) => {
    // Without its own video the recording can only be shown through the clip.
    if (clipFootage) seek("source", clamp(sec, 0, clipFootage.durationSec));
  }, [seek, clipFootage]);

  const inspectorAction = useAction();

  function selectClip(clip: EventClip) {
    setActiveFootageId(clip.footageId);
    setSelectedClipId(clip.id);
    if ((clip.trackedBoxes?.length ?? 0) > 0) setXrayEnabled(true);
    if (isBusy(clip)) {
      seekToSourceSec(clip.startSec);
    } else {
      setViewMode("clip");
      setPlayerTime(0);
      setPendingSeekSec(0);
    }
  }

  /** Opens a recording on its first clip, or on the recording itself when it has none. */
  function selectFootage(footageId: string) {
    const first = groupBySearch(ready.filter(c => c.footageId === footageId))[0]?.clips[0];
    setActiveFootageId(footageId);
    if (first) { selectClip(first); return; }
    setSelectedClipId("");
    setPlayerTime(0);
    setPendingSeekSec(0);
  }

  async function createClip({ startSec, endSec }: Span) {
    if (!clipFootage) return;
    await inspectorAction.run(async () => {
      const created = await api.createManualClip(clipFootage.id, {
        startSec, endSec, aspectRatio: selectedClip?.aspectRatio ?? "9:16", mode: "HIGHLIGHTS", autoAnalyze: true,
      });
      update(prev => [...(prev ?? []), created]);
      selectClip(created);
    });
  }

  async function resizeClip(clip: EventClip, span: Span) {
    setActiveFootageId(clip.footageId);
    setSelectedClipId(clip.id);
    seekToSourceSec(span.startSec);
    // The bar keeps its new size while the api saves it.
    update(prev => (prev ?? []).map(c => c.id === clip.id ? { ...c, ...span } : c));
    await inspectorAction.run(async () => {
      try {
        const updated = await api.editClip(clip.id, { ...span, reanalyze: true });
        update(prev => (prev ?? []).map(c => c.id === updated.id ? updated : c));
      } catch (problem) {
        await reload();
        throw problem;
      }
    });
  }

  async function applyTitle() {
    if (!selectedClip) return;
    const next = titleDraft.trim();
    if (!next || next === selectedClip.title) return;
    await inspectorAction.run(async () => {
      const updated = await api.editClip(selectedClip.id, { title: next });
      update(prev => (prev ?? []).map(c => c.id === updated.id ? updated : c));
    });
  }

  async function changeAspect(nextAspect: AspectRatio) {
    if (!selectedClip || nextAspect === selectedClip.aspectRatio) return;
    await inspectorAction.run(async () => {
      const updated = await api.editClip(selectedClip.id, { aspectRatio: nextAspect });
      update(prev => (prev ?? []).map(c => c.id === updated.id ? updated : c));
    });
  }

  async function toggleVisibility() {
    if (!selectedClip) return;
    const next: ClipVisibility = selectedClip.visibility === "PRIVATE_BRAND" ? "SHARED_WITH_CREATORS" : "PRIVATE_BRAND";
    await inspectorAction.run(async () => {
      const updated = await api.setClipVisibility(selectedClip.id, next);
      update(prev => (prev ?? []).map(c => c.id === updated.id ? updated : c));
    });
  }

  async function reanalyzeSelected() {
    if (!selectedClip) return;
    await inspectorAction.run(async () => {
      const updated = await api.analyzeClip(selectedClip.id);
      update(prev => (prev ?? []).map(c => c.id === updated.id ? updated : c));
    });
  }

  async function connectTikTok(link: string, wanted: Wanted) {
    setConnectingTikTok(true);
    try {
      await tiktokLive.start(event.id, link, wanted);
      await reloadLive();
    } finally {
      setConnectingTikTok(false);
    }
  }

  function submitUpload(change: FormEvent<HTMLFormElement>) {
    change.preventDefault();
    if (!uploadFile) return;
    startNewRecording();
    void clipVideo(event.id, uploadFile, mode, saved => {
      showSavedClips(saved);
      void reloadFootage();
    }, { aspectRatio: uploadAspect, maxClips });
    change.currentTarget.reset();
    setUploadFile(undefined);
    setSourceDrawer(null);
  }

  const detectedBrands = useMemo(
    () => aggregateDetectedBrands(selectedClip?.trackedBoxes),
    [selectedClip?.trackedBoxes],
  );
  const hasCompetitor = detectedBrands.some(b => b.isCompetitor);

  const sourceTime = useMemo(() => {
    if (viewMode === "source") return playerTime;
    return (selectedClip?.startSec ?? 0) + playerTime;
  }, [viewMode, playerTime, selectedClip?.startSec]);

  // Numbered from the oldest; 0 when there is no recording.
  const recordingNo = selectedFootage ? footageList.length - footageList.indexOf(selectedFootage) : 0;

  const isShared = selectedClip?.visibility === "SHARED_WITH_CREATORS";
  const playerUrl = viewMode === "source" && clipFootage
    ? clipFootage.videoUrl
    : (selectedClip?.clipUrl ?? clipFootage?.videoUrl ?? "");

  return (
    <div className="studio stack">
      <header className="studio-tools">
        <h2><FilmStrip size={25} weight="duotone" aria-hidden /> {standalone ? event.title : "Clip Studio"}</h2>
        <div className="row">
          {event.status === "OPEN" && (
            <button
              className="button"
              aria-expanded={sourceDrawer === "live"}
              onClick={() => toggleDrawer("live")}
            >
              <Broadcast size={19} aria-hidden /> Connect a live
            </button>
          )}
          <button
            className="button primary"
            aria-expanded={sourceDrawer === "upload"}
            onClick={() => toggleDrawer("upload")}
          >
            <UploadSimple size={19} aria-hidden /> Upload recording
          </button>
        </div>
      </header>

      {(event.status === "OPEN" || liveActive) && (
        <LivePanel
          expanded={sourceDrawer === "live"}
          event={event}
          camera={camera}
          tiktok={tiktok}
          onConnect={connectTikTok}
          reload={reloadLive}
          processing={working > 0}
        />
      )}

      <form className="panel stack" hidden={sourceDrawer !== "upload"} onSubmit={submitUpload}>
        <h2>New recording</h2>
        <VideoPicker label="Event recording" hint="MP4" file={uploadFile} onPick={setUploadFile} />
        <div className="choice" role="radiogroup" aria-label="What to look for">
          <label>
            <input type="radio" name="mode" checked={mode === "HIGHLIGHTS"} onChange={() => setMode("HIGHLIGHTS")} />
            Highlights<small>The moments people will share</small>
          </label>
          <label>
            <input type="radio" name="mode" checked={mode === "SPONSOR"} onChange={() => setMode("SPONSOR")} />
            Sponsor<small>Moments where your logo is on screen</small>
          </label>
        </div>
        <div className="fields">
          <label>
            Aspect ratio
            <select value={uploadAspect} onChange={e => setUploadAspect(e.target.value as AspectRatio)}>
              {ASPECT_OPTIONS.map(opt => <option key={opt} value={opt}>{opt}</option>)}
            </select>
          </label>
          <label>
            Max clips
            <select value={maxClips} onChange={e => setMaxClips(Number(e.target.value))}>
              {[1, 2, 3, 4, 5, 6].map(n => <option key={n} value={n}>{n} {n === 1 ? "clip" : "clips"}</option>)}
            </select>
          </label>
        </div>
        <div className="row">
          <button className="button primary" disabled={!uploadFile}>Make clips</button>
          {isMock && <span className="muted">Demo: clips use the sample festival video & AI X-Ray tracks.</span>}
        </div>
      </form>

      {!clips && !jobs.length && <Waiting error={error} retry={reload} />}

      {jobs.length > 0 && (
        <section className="panel stack tight" aria-label="New recording">
          <h2>New recording</h2>
          {jobs.map(job => (
            <div key={job.id} className="between new-recording">
              <div className="row">
                {job.result
                  ? <Badge tone={job.result.failed ? "bad" : "muted"}>{job.result.failed ? "Failed" : "No clips"}</Badge>
                  : <span className="spinner" aria-hidden />}
                <div><strong className="file-name">{job.name}</strong>
                  <p className="muted" role={job.result?.failed ? "alert" : "status"}>{job.result ? job.result.text : job.step}</p></div>
              </div>
              {job.result && <button type="button" className="button small" onClick={() => dismiss(job.id)}>OK</button>}
            </div>
          ))}
        </section>
      )}

      {(choosingNew || waitingForNew) && ready.length > 0 && (
        <p className="muted">
          {choosingNew ? "This starts a new recording. " : "The new clips show up here when they’re ready. "}
          <button type="button" className="text-button" onClick={() => {
            if (choosingNew) setSourceDrawer(null);
            setEarlier(null);
          }}>Back to your earlier clips</button>
        </p>
      )}

      {!choosingNew && !waitingForNew && footageList.length > 0 && (
        <section className="recordings" aria-label="Recordings">
          <h3>{footageList.length > 1 ? "Choose a recording" : "Recording"}</h3>
          <ul>{footageList.map((footage, i) => <li key={footage.id}>
            <RecordingTile footage={footage} name={`Recording #${footageList.length - i}`} open={footage.id === selectedFootage?.id}
              clips={ready.filter(clip => clip.footageId === footage.id).length} onOpen={() => selectFootage(footage.id)} />
          </li>)}</ul>
        </section>
      )}

      {!choosingNew && !waitingForNew && !!(ready.length || clipFootage) && (
        <div className="studio-workbench">
          {/* LEFT: CLIPS BIN */}
          <aside className="panel studio-bin stack tight" aria-label="Clips bin">
            <h3>Clips ({binClips.length})</h3>

            <ul className="bin-list">
              {binGroups.map(group => (
                <li key={group.key}>
                  <h4 className="bin-group">{group.label} <span className="muted">{group.clips.length}</span></h4>
                  <ul className="bin-list" aria-label={group.label}>
                    {group.clips.map(clip => {
                      const statusBadge = clipStatusBadge(clip);
                      const comp = clipHasCompetitor(clip);
                      const isPrivate = clip.visibility === "PRIVATE_BRAND";
                      const active = selectedClip?.id === clip.id;
                      return (
                        <li key={clip.id} className={active ? "bin-item active" : "bin-item"}>
                          <button type="button" className="bin-select" onClick={() => selectClip(clip)}>
                            <strong className="clamp">{clip.title}</strong>
                            <div className="row tight bin-meta">
                              <span className="muted">{(clip.endSec - clip.startSec).toFixed(1)}s</span>
                              {comp && <span className="competitor-dot" title="Competitor logo detected" aria-label="Competitor detected" />}
                              {!UNTAGGED.test(clip.title) && (
                                <Badge tone={clip.reasonTag === "SPONSOR_VISIBLE" ? "good" : "muted"}>
                                  {REASON[clip.reasonTag]}
                                </Badge>
                              )}
                              <Badge tone={isPrivate ? "muted" : "good"}>{isPrivate ? "Private" : "Shared"}</Badge>
                              {statusBadge && <Badge tone={statusBadge.tone}>{statusBadge.label}</Badge>}
                            </div>
                          </button>
                          <button
                            type="button"
                            className="bin-delete"
                            aria-label={`Delete ${clip.title}`}
                            title="Delete clip"
                            onClick={() => { inspectorAction.clear(); setDeletingClip(clip); }}
                          >
                            <Trash size={15} aria-hidden />
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </li>
              ))}
              {!binClips.length && (
                <li className="muted bin-empty">No clips in this recording. Drag across the timeline to make one.</li>
              )}
            </ul>
          </aside>

          {/* CENTER: PREVIEW MONITOR */}
          <section className="panel studio-monitor stack tight" aria-label="Preview monitor">
            <div className="between monitor-toolbar">
              <h3>{viewMode === "clip" && selectedClip ? "Clip" : "Full recording"}{recordingNo > 0 && <span className="muted"> · Recording #{recordingNo}</span>}</h3>

              <div className="row">
                <button
                  type="button"
                  className={`button small ${xrayEnabled && detectedBrands.length ? "xray-on" : ""}`.trim()}
                  aria-pressed={xrayEnabled && detectedBrands.length > 0}
                  disabled={!detectedBrands.length}
                  onClick={() => setXrayEnabled(prev => !prev)}
                  title={detectedBrands.length ? "Toggle AI X-Ray overlay" : "No brands found in this clip, so there is nothing to outline"}
                >
                  <Eye size={16} aria-hidden /> AI X-Ray
                </button>

                {selectedClip && (
                  <div className="tabs" role="group" aria-label="Clip aspect ratio">
                    {ASPECT_OPTIONS.map(opt => (
                      <button
                        key={opt}
                        type="button"
                        aria-pressed={selectedClip.aspectRatio === opt}
                        disabled={inspectorAction.busy}
                        onClick={() => void changeAspect(opt)}
                      >
                        {opt}
                      </button>
                    ))}
                  </div>
                )}

                {selectedClip && !isBusy(selectedClip) && (
                  <a className="button small primary" href={serverUrl(selectedClip.clipUrl)} download>
                    <DownloadSimple size={16} aria-hidden /> .mp4
                  </a>
                )}
                <ExportMenu event={event} footage={clipFootage} clip={selectedClip && !isBusy(selectedClip) ? selectedClip : undefined} />
              </div>
            </div>

            <div className="monitor-viewport">
              {playerUrl ? (
                <XRayVideoPlayer
                  key={`${viewMode}:${playerUrl}`}
                  url={playerUrl}
                  label={selectedClip?.title ?? "Clip studio monitor"}
                  viewMode={viewMode}
                  xrayEnabled={xrayEnabled}
                  trackedBoxes={selectedClip?.trackedBoxes}
                  reframeGeometry={selectedClip?.reframeGeometry}
                  clipStartSec={selectedClip?.startSec ?? 0}
                  clipEndSec={selectedClip?.endSec}
                  videoRef={videoRef}
                  onTimeUpdate={setPlayerTime}
                  onPlayStateChange={setPlaying}
                />
              ) : (
                <div className="empty"><p>Select a clip to watch it.</p></div>
              )}
            </div>

            {clipFootage && (
              <ClipTimeline
                key={clipFootage.id}
                durationSec={clipFootage.durationSec}
                currentTimeSec={sourceTime}
                clips={binClips}
                selectedClipId={selectedClip?.id}
                disabled={inspectorAction.busy}
                controls={(
                  <button type="button" className="button small" onClick={() => {
                    const video = videoRef.current;
                    if (!video) return;
                    if (video.paused) void video.play().catch(() => undefined);
                    else video.pause();
                  }}>
                    {playing ? <Pause size={15} weight="fill" aria-hidden /> : <Play size={15} weight="fill" aria-hidden />}
                    {playing ? "Pause" : "Play"}
                  </button>
                )}
                onSeek={seekToSourceSec}
                onSelectClip={selectClip}
                onResize={(clip, span) => void resizeClip(clip, span)}
                onCreate={span => void createClip(span)}
              />
            )}
            {inspectorAction.message && <p className="error" role="alert">{inspectorAction.message}</p>}
          </section>

          {/* RIGHT: AI INSPECTOR */}
          <aside className="panel studio-inspector stack" aria-label="AI inspector">
            {selectedClip ? (
              <>
                <div className="stack tight">
                  <div className="between">
                    <Badge tone={selectedClip.reasonTag === "SPONSOR_VISIBLE" ? "good" : "muted"}>
                      {REASON[selectedClip.reasonTag]}
                    </Badge>
                    {clipStatusBadge(selectedClip) && (
                      <Badge tone={clipStatusBadge(selectedClip)!.tone}>{clipStatusBadge(selectedClip)!.label}</Badge>
                    )}
                  </div>
                  <label className="stack tight">
                    <span className="sr-only">Clip title</span>
                    <input
                      value={titleDraft}
                      maxLength={120}
                      disabled={inspectorAction.busy}
                      onChange={e => setTitleDraft(e.target.value)}
                      onBlur={() => void applyTitle()}
                      onKeyDown={e => {
                        if (e.key === "Enter") { e.preventDefault(); void applyTitle(); }
                      }}
                    />
                  </label>
                  {selectedClip.reason && <p className="muted">{selectedClip.reason}</p>}
                  <div className="row tight inspector-pills">
                    <Badge tone="muted">{cutFor(selectedClip)}</Badge>
                    <Badge tone="muted">{selectedClip.aspectRatio}</Badge>
                    <Badge tone="muted">{selectedClip.reframe}</Badge>
                  </div>
                </div>

                {selectedClip.status === "FAILED" && (
                  <div className="between inspector-section">
                    <p className="muted">The AI check of this clip didn’t finish.</p>
                    <button type="button" className="button small" disabled={inspectorAction.busy} onClick={() => void reanalyzeSelected()}>
                      <Sparkle size={14} aria-hidden /> Try again
                    </button>
                  </div>
                )}

                {/* Share with Creators */}
                <div className="stack tight inspector-section">
                  <h3>{isShared ? "Shared with creators" : "Share with creators"}</h3>
                  <p className="muted">
                    {isShared ? "Creators can watch and download it on the event’s page." : "Only your brand can see this clip."}
                  </p>
                  <button
                    type="button"
                    className={isShared ? "button small" : "button small primary"}
                    disabled={inspectorAction.busy}
                    onClick={() => void toggleVisibility()}
                  >
                    {isShared
                      ? <><LockSimple size={16} aria-hidden /> Make private</>
                      : <><Globe size={16} aria-hidden /> Share</>}
                  </button>
                  {hasCompetitor && (
                    <div className="notice" role="alert">
                      <span className="row tight">
                        <Warning size={16} weight="fill" aria-hidden />
                        <strong>Banned competitor spotted in frame</strong>
                      </span>
                      Trim or review before sharing with influencers.
                    </div>
                  )}
                </div>

              </>
            ) : (
              <div className="empty"><p>Select a clip to see its details.</p></div>
            )}
          </aside>
        </div>
      )}

      {clips && !ready.length && !liveActive && !jobs.length && !clipFootage && !sourceDrawer && (
        <div className="studio-start">
          <h3>Cut your first highlight</h3>
          <p>Upload an MP4 or try the sample festival video to open Clip Studio.</p>
          <button className="button" onClick={() => setSourceDrawer("upload")}>Choose footage</button>
        </div>
      )}

      {deletingClip && (
        <Dialog title="Delete clip?" onClose={() => { inspectorAction.clear(); setDeletingClip(null); }}>
          <p>Remove “{deletingClip.title}” from this event’s clips?</p>
          {inspectorAction.message && <p className="error" role="alert">{inspectorAction.message}</p>}
          <div className="row">
            <button
              type="button"
              className="button"
              disabled={inspectorAction.busy}
              onClick={() => { inspectorAction.clear(); setDeletingClip(null); }}
            >
              Cancel
            </button>
            <button
              type="button"
              className="button delete-clip"
              disabled={inspectorAction.busy}
              onClick={() => void inspectorAction.run(async () => {
                await api.deleteClip(deletingClip.id);
                update(prev => (prev ?? []).filter(c => c.id !== deletingClip.id));
                setDeletingClip(null);
              })}
            >
              {inspectorAction.busy ? "Deleting…" : "Delete clip"}
            </button>
          </div>
        </Dialog>
      )}
    </div>
  );
}

/** Clip cards under what found them. Two searches can pick the same moment; the headings say why both are there. */
/** `extra`: shown under each clip's buttons (the fork's Send to TikTok drafts / YouTube private). */
export function ClipGroups({ clips, extra }: { clips: EventClip[]; extra?: (clip: EventClip) => ReactNode }) {
  return <div className="clip-groups">
    {groupBySearch(clips).map(({ key, label, clips }) => <section className="clip-group" key={key} aria-label={label}>
      <h3>{label} <span className="muted">{clips.length}</span></h3>
      <div className="clip-row">{clips.map(clip => <ClipCard key={clip.id} clip={clip} extra={extra?.(clip)} />)}</div>
    </section>)}
  </div>;
}

/** Read-only clip card used in the Influencer media kit (strictly no edit/trim/delete/share controls). */
function ClipCard({ clip, extra }: { clip: EventClip; extra?: ReactNode }) {
  const hasBoxes = (clip.trackedBoxes?.length ?? 0) > 0;
  const [xray, setXray] = useState(hasBoxes);

  return (
    <article className="panel clip">
      <div className="clip-stage">
        <XRayVideoPlayer
          url={clip.clipUrl}
          label={clip.title}
          viewMode="clip"
          xrayEnabled={xray}
          trackedBoxes={clip.trackedBoxes}
          reframeGeometry={clip.reframeGeometry}
          hookPreviewText={isMock ? clip.hookText : undefined}
          showNativeControls
        />
      </div>
      <div className="clip-info stack">
        <div className="row">
          {!UNTAGGED.test(clip.title) && (
            <Badge tone={clip.reasonTag === "SPONSOR_VISIBLE" ? "good" : "muted"}>
              {REASON[clip.reasonTag]}
            </Badge>
          )}
          <span className="muted">{clock(clip.startSec)}–{clock(clip.endSec)}</span>
        </div>
        <h4>{clip.title}</h4>
        {clip.reason && <p className="muted">{clip.reason}</p>}
        <div className="row clip-actions">
          <button
            type="button"
            className={`button small ${xray && hasBoxes ? "xray-on" : ""}`.trim()}
            aria-pressed={xray && hasBoxes}
            disabled={!hasBoxes}
            title={hasBoxes ? "Toggle AI X-Ray bounding boxes" : "No tracked brand boxes for this clip"}
            onClick={() => setXray(prev => !prev)}
          >
            <Eye size={16} aria-hidden /> AI X-Ray
          </button>
          <a className="button primary" href={serverUrl(clip.clipUrl)} download>
            <DownloadSimple size={18} aria-hidden /> Download
          </a>
        </div>
        {extra}
      </div>
    </article>
  );
}
