export type Span = { startSec: number; endSec: number };

/** What the api accepts for a clip (contracts/api.md). */
export const MIN_SEC = 0.5;
export const MAX_SEC = 60;
const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), Math.max(min, max));
const span = (startSec: number, endSec: number): Span => ({ startSec: Math.round(startSec * 100) / 100, endSec: Math.round(endSec * 100) / 100 });

/** Puts clips that overlap in rows of their own, so none covers another. Gives each clip's row, in the order of `clips`. */
export function stackRows(clips: Span[]): number[] {
  const ends: number[] = [];
  const rows = new Map<Span, number>();
  for (const clip of [...clips].sort((a, b) => a.startSec - b.startSec)) {
    const free = ends.findIndex(end => end <= clip.startSec);
    const row = free < 0 ? ends.length : free;
    ends[row] = clip.endSec;
    rows.set(clip, row);
  }
  return clips.map(clip => rows.get(clip)!);
}

/** Moves one edge of a clip to `sec`, as far as its length and the recording allow. */
export function resizeSpan(clip: Span, edge: "start" | "end", sec: number, duration: number): Span {
  return edge === "start"
    ? span(clamp(sec, Math.max(0, clip.endSec - MAX_SEC), clip.endSec - MIN_SEC), clip.endSec)
    : span(clip.startSec, clamp(sec, clip.startSec + MIN_SEC, Math.min(duration, clip.startSec + MAX_SEC)));
}

/** The part of the recording selected by dragging from one moment to another, in either direction. */
export function dragSpan(from: number, to: number, duration: number): Span {
  const length = clamp(Math.abs(to - from), Math.min(MIN_SEC, duration), MAX_SEC);
  const startSec = clamp(to < from ? from - length : from, 0, duration - length);
  return span(startSec, startSec + length);
}
