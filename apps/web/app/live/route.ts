import { spawn, type ChildProcess } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { API, EVENT, fail, owner, phraseProblem, python, repoRoot } from "./server";
import type { LiveStatus } from "@/lib/live";

// Records a TikTok Live on the machine this web app runs on, with scripts/live-capture/live_to_event.py.
// Only for `npm run dev` or `npm start` on a laptop with FFmpeg and yt-dlp: a hosted copy has neither.
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const LINK = /^https:\/\/(?:www\.)?tiktok\.com\/@[\w.-]{1,40}\/live\/?(?:\?\S*)?$/;
const MINUTES = 30;

type Recording = { event: string; link: string; startedAt: string; statusFile: string; child: ChildProcess; errors: string };
// On globalThis, so a reload of this module in development doesn't lose a running recording.
const store = globalThis as typeof globalThis & { hypeupLive?: Recording };

const running = (recording: Recording) => recording.child.exitCode === null && recording.child.signalCode === null && recording.child.pid !== undefined;

function friendly(problem: string) {
  if (/not currently live|is offline|room.*not/i.test(problem)) return "This account isn’t live right now. Start the live in TikTok, then try again.";
  if (/No module named/i.test(problem)) return "yt-dlp isn’t installed. Run: pip install yt-dlp";
  return problem;
}

function describe(recording: Recording): LiveStatus {
  let saved: Partial<LiveStatus> = {};
  try { saved = JSON.parse(readFileSync(recording.statusFile, "utf8")); } catch { /* not written yet */ }
  let state = saved.state ?? "connecting";
  let problem = saved.problem;
  if (!running(recording) && state !== "done" && state !== "failed") {
    state = "failed";
    problem ||= recording.errors.trim().split("\n").at(-1) || "The recording stopped unexpectedly.";
  }
  return {
    state, link: recording.link, startedAt: recording.startedAt, clips: saved.clips ?? 0, samples: saved.samples ?? 0,
    failures: saved.failures ?? 0, ...(saved.processing && running(recording) && { processing: saved.processing }), ...(problem && { problem: friendly(problem) }),
  };
}

export async function GET(request: Request) {
  const recording = store.hypeupLive;
  const event = new URL(request.url).searchParams.get("event");
  return Response.json(recording && recording.event === event ? describe(recording) : null);
}

export async function POST(request: Request) {
  const { event, link, phrase = "", modes = [] } = await request.json().catch(() => ({})) as Record<"event" | "link" | "phrase" | "modes", unknown>;
  if (typeof event !== "string" || !EVENT.test(event)) return fail(400, "BAD_REQUEST", "Which event is this for?");
  if (typeof link !== "string" || !LINK.test(link)) return fail(400, "BAD_REQUEST", "Use a link like https://www.tiktok.com/@name/live");
  if (typeof phrase !== "string" || phraseProblem(phrase)) return fail(400, "BAD_REQUEST", phraseProblem(String(phrase)));
  if (!Array.isArray(modes) || modes.some(mode => mode !== "HIGHLIGHTS" && mode !== "SPONSOR") || !(modes.length || phrase)) {
    return fail(400, "BAD_REQUEST", "Choose what to clip.");
  }
  const user = await owner(request, event).catch(() => undefined);
  if (user === undefined) return fail(502, "OFFLINE", "Can’t reach the HypeUp server. Check that it’s running, then try again.");
  if (!user) return fail(403, "FORBIDDEN", "Only the brand that owns this event can connect a live.");
  if (store.hypeupLive && running(store.hypeupLive)) return fail(409, "ALREADY_RECORDING", "Another live is being recorded. Stop it first.");
  const root = repoRoot();
  if (!root) return fail(501, "NOT_AVAILABLE", "Recording only works when HypeUp runs from the project folder.");

  const folder = resolve(root, "tmp/live-capture");
  mkdirSync(folder, { recursive: true });
  const startedAt = new Date().toISOString();
  const statusFile = join(folder, `status-${Date.now()}.json`);
  const child = spawn(python(root), [
    join(root, "scripts/live-capture/live_to_event.py"), link, "--event", event, "--user", user, "--api", API,
    "--minutes", String(MINUTES), "--status", statusFile, ...(modes.length ? ["--modes", [...new Set(modes)].join(",")] : []), ...(phrase ? [`--phrase=${phrase}`] : []),
  ], { cwd: root, stdio: ["pipe", "ignore", "pipe"], windowsHide: true, env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  const recording: Recording = { event, link, startedAt, statusFile, child, errors: "" };
  child.stderr?.on("data", chunk => { recording.errors = (recording.errors + chunk).slice(-2000); });
  child.on("error", () => { recording.errors = "Python wasn’t found on this computer."; });
  child.stdin?.on("error", () => undefined);
  store.hypeupLive = recording;
  return Response.json(describe(recording), { status: 201 });
}

export async function DELETE(request: Request) {
  const event = new URL(request.url).searchParams.get("event") ?? "";
  const recording = store.hypeupLive;
  if (!recording || recording.event !== event) return fail(404, "NOT_FOUND", "No live is being recorded for this event.");
  if (!await owner(request, event).catch(() => null)) return fail(403, "FORBIDDEN", "Only the brand that owns this event can stop it.");
  if (running(recording)) {
    if (describe(recording).state === "connecting") {
      // Nothing is recorded yet, so there is nothing to finish.
      store.hypeupLive = undefined;
      recording.child.kill();
      return Response.json(null);
    }
    recording.child.stdin?.write("stop\n");
  }
  return Response.json(describe(recording));
}
