import type { EventClip } from "@contracts/types";

export interface ClipGroup { key: string; label: string; clips: EventClip[] }

/** Clips the brand cut itself, rather than the AI. */
export const MANUAL_GROUP = { key: "manual", label: "Manual" };

/** Which search found the clip. Each one cuts on its own, so two of them can pick the same moment. */
function foundBy(clip: EventClip): { key: string; label: string } {
  if (clip.origin === "MANUAL") return MANUAL_GROUP;
  const phrase = clip.phrase?.trim();
  if (phrase) return { key: "phrase:" + phrase.toLowerCase(), label: `Said “${phrase}”` };
  return clip.mode === "SPONSOR" ? { key: "sponsor", label: "Sponsor" } : { key: "highlights", label: "Highlights" };
}

const ORDER = ["sponsor", "highlights", "manual"];

/**
 * Groups clips by what found them, keeping their order inside each group. Phrases come first, then a fixed order,
 * so groups don't trade places while a live adds clips.
 */
export function groupBySearch(clips: EventClip[]): ClipGroup[] {
  const groups = new Map<string, ClipGroup>();
  for (const clip of clips) {
    const search = foundBy(clip);
    const group = groups.get(search.key);
    if (group) group.clips.push(clip);
    else groups.set(search.key, { ...search, clips: [clip] });
  }
  return [...groups.values()].sort((a, b) =>
    ORDER.indexOf(a.key) - ORDER.indexOf(b.key) || a.key.localeCompare(b.key));
}
