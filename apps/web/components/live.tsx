"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Campaign, ClipMode } from "@contracts/types";
import { isMock } from "@/lib/api";
import { clock } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { isActive, tiktokLive, type useCamera, type LiveStatus, type Wanted } from "@/lib/live";

type Source = "TIKTOK" | "CAMERA";

/** Connects a running live to the event. Its clips show up in the list below while it is still on. */
export function LivePanel({ event, camera, tiktok, onConnect, reload, processing, expanded }: {
  event: Campaign; camera: ReturnType<typeof useCamera>; tiktok?: LiveStatus | null;
  onConnect: (link: string, wanted: Wanted) => Promise<void>; reload: () => Promise<void>; processing: boolean; expanded: boolean;
}) {
  const [source, setSource] = useState<Source>(isMock ? "CAMERA" : "TIKTOK");
  const [allowed, setAllowed] = useState(false);
  const [modes, setModes] = useState<ClipMode[]>(["HIGHLIGHTS"]);
  const [listen, setListen] = useState(false);
  const [phrase, setPhrase] = useState("");
  const { busy, message, run } = useAction();
  const active = isActive(camera.status) ? "CAMERA" : isActive(tiktok) ? "TIKTOK" : null;

  const toggle = (mode: ClipMode) => setModes(old => old.includes(mode) ? old.filter(item => item !== mode) : [...old, mode]);
  function connect(submit: FormEvent<HTMLFormElement>) {
    submit.preventDefault();
    const form = new FormData(submit.currentTarget);
    const wanted: Wanted = { modes, phrase: listen ? phrase.trim() : "" };
    run(async () => {
      if (!modes.length && !listen) throw new Error("Choose at least one thing to clip.");
      if (source === "CAMERA") { camera.start(wanted); return; }
      await onConnect(String(form.get("link")).trim(), wanted);
    });
  }

  if (active === "CAMERA") return <LiveNow status={camera.status!} name="your camera" stream={camera.stream} processing={processing} phrase={listen ? phrase : ""} onStop={camera.stop} />;
  if (active === "TIKTOK") return <LiveNow status={tiktok!} name={tiktok!.link?.match(/@[\w.-]+/)?.[0] ?? "TikTok"} busy={busy} message={message} processing={processing} phrase={listen ? phrase : ""}
    onStop={() => run(async () => { await tiktokLive.stop(event.id); await reload(); })} />;

  const last = source === "CAMERA" ? camera.status : tiktok;
  return <form className="panel stack" hidden={!expanded} onSubmit={connect}>
    <h2>Connect a live</h2>
    <div className="choice" role="radiogroup" aria-label="Where the live comes from">
      <label><input type="radio" name="source" checked={source === "TIKTOK"} disabled={isMock} onChange={() => setSource("TIKTOK")} />TikTok Live
        <small>{isMock ? "Needs the HypeUp server, so it’s off in demo mode" : "From the link of a live that’s on now"}</small></label>
      <label><input type="radio" name="source" checked={source === "CAMERA"} onChange={() => setSource("CAMERA")} />Camera test
        <small>This computer’s camera and microphone, without TikTok</small></label>
    </div>
    {source === "TIKTOK" && <>
      <label>Link to the live<input type="url" name="link" required placeholder="https://www.tiktok.com/@you/live" pattern="https://(www\.)?tiktok\.com/@[\w.\-]+/live/?(\?.*)?" title="A link like https://www.tiktok.com/@you/live" /></label>
      <label className="check"><input type="checkbox" required checked={allowed} onChange={change => setAllowed(change.target.checked)} />This is my live, or its owner agreed to the recording</label>
    </>}
    <fieldset>
      <legend>What to clip</legend>
      <div className="choice">
        <label><input type="checkbox" checked={modes.includes("HIGHLIGHTS")} onChange={() => toggle("HIGHLIGHTS")} />Highlights<small>The moments people will share</small></label>
        <label><input type="checkbox" checked={modes.includes("SPONSOR")} onChange={() => toggle("SPONSOR")} />Sponsor<small>Moments where your logo is on screen</small></label>
        {!isMock && <label><input type="checkbox" checked={listen} onChange={change => setListen(change.target.checked)} />A phrase<small>When someone says it, in Romanian</small></label>}
      </div>
    </fieldset>
    {listen && <label>Phrase<input value={phrase} onChange={change => setPhrase(change.target.value)} required minLength={3} maxLength={120} placeholder="energie toată noaptea" />
      <small>The sound goes to Deepgram to find the phrase.</small></label>}
    <div className="row">
      <button className="button primary" disabled={busy}>{busy ? "Connecting…" : source === "CAMERA" ? "Start camera" : "Connect live"}</button>
      <span className="muted">{source === "CAMERA" ? "Keep this page open while you film. Clips come every 30 seconds." : "Clips come about every 30 seconds, for up to 30 minutes."}</span>
    </div>
    {message && <p className="error" role="alert">{message}</p>}
    {last && <Result status={last} />}
  </form>;
}

const made = (clips: number) => clips === 1 ? "1 clip" : `${clips} clips`;

function Samples({ status }: { status: LiveStatus }) {
  if (!status.samples) return null;
  return <div className="notice" role="status"><span><strong>{made(status.samples)} below {status.samples === 1 ? "is a sample" : "are samples"}, not from this live</strong>
    {isMock ? "Demo mode can’t cut your video." : "The clip service is off or couldn’t cut this video."}</span></div>;
}

function Result({ status }: { status: LiveStatus }) {
  if (status.state === "failed") return <p className="error" role="alert">{status.problem ?? "The recording stopped unexpectedly."}</p>;
  return <>
    <p role="status">The live ended. {status.clips ? `${made(status.clips)} made, see below.` : "Nothing stood out, so no clips were made."}</p>
    {status.failures > 0 && <p className="error">Some parts couldn’t be turned into clips. {status.problem}</p>}
    <Samples status={status} />
  </>;
}

const STATE = { connecting: "Connecting to", recording: "Recording", finishing: "Finishing", done: "", failed: "" };

function LiveNow({ status, name, stream, phrase, processing, busy = false, message, onStop }: {
  status: LiveStatus; name: string; processing: boolean; phrase?: string; stream?: MediaStream | null; busy?: boolean; message?: string; onStop: () => void;
}) {
  const preview = useRef<HTMLVideoElement>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { if (preview.current) preview.current.srcObject = stream ?? null; }, [stream]);
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  const finishing = status.state === "finishing";
  return <section className="panel stack">
    <div className={stream ? "live-now with-camera" : "live-now"}>
      {stream && <video ref={preview} autoPlay muted playsInline aria-label="Camera preview" />}
      <div className="stack">
        <div className="row">{status.state === "recording" ? <span className="live-dot" aria-hidden /> : <span className="spinner" aria-hidden />}
          <h2 role="status">{STATE[status.state]} {name}</h2></div>
        <div className="figures">
          {!finishing && <div className="figure"><strong>{clock(Math.max(0, Math.floor((now - Date.parse(status.startedAt)) / 1000)))}</strong><span>since it started</span></div>}
          <div className="figure"><strong>{status.clips}</strong><span>{status.clips === 1 ? "clip so far" : "clips so far"}</span></div>
        </div>
        <p className="muted">{finishing ? "Turning the last part into clips…" : processing ? "Looking for clips in the last part, see below." : status.clips ? "New clips show up below on their own." : phrase ? "Say it, and the clip shows up below within about a minute."
          : now - Date.parse(status.startedAt) > 75_000 ? "Nothing has stood out yet. Still watching." : "Clips show up here when something stands out, about a minute after it happens."}</p>
        {phrase && !finishing && <p>Listening for “{phrase}”</p>}
        {status.failures > 0 && <p className="error" role="alert">Part of the live couldn’t be turned into clips. {status.problem}</p>}
        {message && <p className="error" role="alert">{message}</p>}
        {!finishing && <div className="row"><button type="button" className="button" disabled={busy} onClick={onStop}>Stop</button></div>}
      </div>
    </div>
    <Samples status={status} />
  </section>;
}
