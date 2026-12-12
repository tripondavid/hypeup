import { useCallback, useEffect, useRef, useState } from "react";
import type { ClipMode, EventClip } from "@contracts/types";
import { api, readSession } from "./api";
import { ApiError, errorText } from "./errors";
import { clock } from "./format";
import { addJob } from "./processing";

export type LiveState = "connecting" | "recording" | "finishing" | "done" | "failed";
export type LiveStatus = {
  state: LiveState; startedAt: string; clips: number; failures: number;
  /** Ready-made rehearsal clips, which the api returns when the ai-worker is off. */
  samples: number;
  /** The part that is being turned into clips right now, e.g. "0:30–1:00". Camera parts are in lib/processing.ts instead. */
  processing?: string;
  link?: string; problem?: string;
};
/** What to look for in the live. Each part is checked for all of it. */
export type Wanted = { modes: ClipMode[]; phrase: string };
export const isActive = (status?: LiveStatus | null) => !!status && ["connecting", "recording", "finishing"].includes(status.state);

/** The web app's own route (app/live/route.ts), not the api. */
async function call<T = LiveStatus | null>(method: string, path: string, query: Record<string, string>, body?: object | Blob): Promise<T> {
  const file = body instanceof Blob;
  const signal = method === "GET" ? AbortSignal.timeout(10_000) : undefined;
  const response = await fetch(`${path}?${new URLSearchParams(query)}`, {
    method, headers: { Authorization: `Bearer ${readSession()?.token}`, ...(body && { "Content-Type": file ? "video/mp4" : "application/json" }) },
    body: file ? body : body && JSON.stringify(body),
    ...(signal && { cache: "no-store", signal }),
  });
  const reply = await response.json().catch(() => null);
  signal?.throwIfAborted();
  if (!response.ok) throw new ApiError(response.status, reply?.error?.code ?? "HTTP_ERROR", reply?.error?.message ?? "The recording couldn’t be reached. Try again.");
  return reply;
}
export const tiktokLive = {
  status: (event: string) => call("GET", "/live", { event }),
  start: (event: string, link: string, wanted: Wanted) => call("POST", "/live", {}, { event, link, ...wanted }),
  stop: (event: string) => call("DELETE", "/live", { event }),
};

/** With a phrase, each part repeats the end of the one before, so words said across two parts are heard whole. */
const REPEAT_MS = 6_000;
const PART_MS = 30_000, SHORTEST_PART_MS = 7_500, LONGEST_MS = 30 * 60_000;
const MP4 = ["video/mp4;codecs=avc1.42E01F,mp4a.40.2", "video/mp4;codecs=avc1,mp4a.40.2", "video/mp4;codecs=avc1,opus", "video/mp4"];

function cameraProblem(error: unknown) {
  if (!(error instanceof DOMException)) return errorText(error);
  if (error.name === "NotAllowedError") return "The browser blocked the camera or microphone. Allow both for this site, then try again.";
  if (error.name === "NotFoundError") return "No camera or microphone was found.";
  if (error.name === "NotReadableError") return "Another app is using the camera. Close it, then try again.";
  return error.message;
}

/** Test source: films with this device's camera and microphone and sends 30 s parts, like the TikTok script does. */
export function useCamera(event: string, onReady: (clips: EventClip[]) => void) {
  const [status, setStatus] = useState<LiveStatus | null>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const halt = useRef<() => void>(() => undefined);
  const update = useCallback((change: Partial<LiveStatus>) => setStatus(old => old && { ...old, ...change }), []);

  const start = useCallback(async ({ modes, phrase }: Wanted) => {
    setStatus({ state: "connecting", startedAt: new Date().toISOString(), clips: 0, samples: 0, failures: 0 });
    let source: MediaStream | undefined;
    let cancelled = false;
    halt.current = () => { cancelled = true; };
    try {
      const type = MP4.find(name => typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(name));
      if (!type) throw new Error("This browser can’t record MP4. Use an up-to-date Chrome or Edge.");
      if (!navigator.mediaDevices) throw new Error("The camera only works on localhost or over HTTPS.");
      source = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: true });
      const live = source;
      if (cancelled) { live.getTracks().forEach(track => track.stop()); setStatus(null); return; }
      setStream(live);
      update({ state: "recording", startedAt: new Date().toISOString() });

      let uploads = Promise.resolve(), clips = 0, samples = 0, failures = 0;
      const send = (part: Blob, repeated: number, from: number, to: number) => {
        const job = addJob(event, `Camera, ${clock(Math.floor(from / 1000))}–${clock(Math.floor(to / 1000))}`, "Waiting for the part before it…");
        // One part at a time, so clips arrive in order.
        uploads = uploads.then(async () => {
          job.step("Finding clips in it…");
          try {
            if (phrase) {
              const made = await call<{ clips: number; samples: number }>("POST", "/live/phrase", { event, phrase, repeated: String(repeated / 1000) }, part);
              update({ clips: clips += made.clips, samples: samples += made.samples });
            }
            if (!modes.length) return;
            const footage = await api.uploadFootage(event, new File([part], "camera.mp4", { type: "video/mp4" }));
            for (const mode of modes) {
              const made = await api.makeClips(footage.id, mode);
              if (made.length) onReady(made);
              const ready = made.filter(clip => /^\/(media\/)?demo\//.test(clip.clipUrl)).length;
              update({ clips: clips += made.length - ready, samples: samples += ready });
            }
          } catch (error) { update({ failures: ++failures, problem: errorText(error) }); }
          finally { job.finish(); }
        });
      };

      await new Promise<void>(done => {
        const began = Date.now();
        let over = false;
        let timer: ReturnType<typeof setTimeout>;
        const recorders = new Set<MediaRecorder>();
        const record = (repeated: number) => {
          const chunks: Blob[] = [], from = Date.now();
          const current = new MediaRecorder(live, { mimeType: type, videoBitsPerSecond: 4_000_000 });
          current.ondataavailable = ({ data }) => { if (data.size) chunks.push(data); };
          current.onstop = () => {
            recorders.delete(current);
            if (Date.now() - from >= SHORTEST_PART_MS) send(new Blob(chunks, { type: "video/mp4" }), repeated, from - began, Date.now() - began);
            if (over && !recorders.size) done();
          };
          recorders.add(current);
          current.start();
          timer = setTimeout(() => {
            if (Date.now() - began >= LONGEST_MS) return halt.current();
            // The next part starts first, so nothing is lost between two parts.
            const repeat = phrase ? REPEAT_MS : 0;
            record(repeat);
            if (repeat) setTimeout(() => { if (current.state !== "inactive") current.stop(); }, repeat);
            else current.stop();
          }, PART_MS);
        };
        halt.current = () => {
          if (over) return;
          over = true;
          clearTimeout(timer);
          [...recorders].forEach(recorder => recorder.stop());
        };
        // Unplugged camera, or access taken back.
        live.getTracks().forEach(track => { track.onended = () => halt.current(); });
        record(0);
      });
      live.getTracks().forEach(track => track.stop());
      setStream(null);
      update({ state: "finishing" });
      await uploads;
      update({ state: "done" });
    } catch (error) {
      source?.getTracks().forEach(track => track.stop());
      setStream(null);
      update({ state: "failed", problem: cameraProblem(error) });
    }
  }, [event, onReady, update]);

  const stop = useCallback(() => halt.current(), []);
  // Leaving the page turns the camera off.
  useEffect(() => () => halt.current(), []);
  return { status, stream, start, stop };
}
