import { useSyncExternalStore } from "react";
import type { ClipMode, EventClip } from "@contracts/types";
import { api, type MakeClipsOptions } from "./api";
import { errorText } from "./errors";

/** A video that is being turned into clips. With `result` it is over, and that is what the user should know. */
export type Job = { id: number; event: string; name: string; step: string; result?: { text: string; failed: boolean } };

// Outside React, so the cards are still there after switching tabs or pages.
let jobs: Job[] = [];
let last = 0;
const listeners = new Set<() => void>();
const none: Job[] = [];
function save(next: Job[]) { jobs = next; listeners.forEach(listener => listener()); }
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

export const useJobs = () => useSyncExternalStore(subscribe, () => jobs, () => none);
export const dismiss = (id: number) => save(jobs.filter(job => job.id !== id));

export function addJob(event: string, name: string, step: string) {
  const id = ++last;
  save([...jobs, { id, event, name, step }]);
  const change = (values: Partial<Job>) => save(jobs.map(job => job.id === id ? { ...job, ...values } : job));
  return {
    step: (text: string) => change({ step: text }),
    /** Without a message the card goes away, because the clips are there instead. */
    finish: (text?: string, failed = false) => text ? change({ result: { text, failed } }) : dismiss(id),
  };
}

export async function clipVideo(event: string, video: File, mode: ClipMode, onReady: (clips: EventClip[]) => void,
  options?: MakeClipsOptions) {
  const job = addJob(event, video.name, "Uploading…");
  try {
    const { id } = await api.uploadFootage(event, video);
    job.step(mode === "SPONSOR" ? "Looking for your logo…" : "Watching it to find the best moments…");
    const made = await api.makeClips(id, mode, options);
    if (made.length) onReady(made);
    job.finish(made.length ? undefined : mode === "SPONSOR" ? "Your logo wasn’t found in this video, so there are no sponsor clips."
      : "Nothing stood out in this video, so no clips were made.");
  } catch (error) { job.finish(errorText(error), true); }
}
