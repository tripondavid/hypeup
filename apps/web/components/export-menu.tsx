"use client";

import { useEffect, useRef, useState } from "react";
import { CaretDown, Export } from "@phosphor-icons/react";
import type { Campaign, EventClip, Footage } from "@contracts/types";
import { api, type ExportKind } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { captionWithRequirements } from "@/lib/rules";

/** A ready-to-paste caption for TikTok or Reels: the clip's hook or title, the brand, then the event's required tags. */
export function postCaption(clip: EventClip, event: Campaign) {
  const line = [clip.hookText || clip.title, `@ ${event.orgName}`].filter(Boolean).join(" ");
  return captionWithRequirements(line, event.rules);
}

/**
 * Export for editing programs and social apps. Editing formats cut the ORIGINAL recording at each clip's in/out point,
 * so an editor keeps full quality; the .mp4 next to this menu is the finished vertical clip for posting as it is.
 */
export function ExportMenu({ event, footage, clip }: { event: Campaign; footage?: Footage; clip?: EventClip }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const { busy, message, run } = useAction();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {  // the confirmation fades after a few seconds; errors stay until the next try
    if (!note || busy) return;
    const timer = setTimeout(() => setNote(""), 4500);
    return () => clearTimeout(timer);
  }, [note, busy]);
  useEffect(() => {  // close on a click outside or Escape
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  // Close first, then one note in the same floating spot: "Preparing…" while it downloads, then the result.
  const get = (kind: ExportKind, id: string | undefined, done: string) => {
    if (!id) return;
    setOpen(false);
    setNote(kind === "zip" ? "Preparing the package (it includes the full recording)…" : "Preparing the file…");
    run(async () => {
      await api.exportClips(kind, id);
      setNote(done);
    });
  };
  const copy = () => {
    if (!clip) return;
    setOpen(false);
    run(async () => {
      await navigator.clipboard.writeText(postCaption(clip, event));
      setNote("Caption copied, with the event’s required hashtags and disclosure.");
    });
  };

  return <div className="export-menu" ref={box}>
    <button type="button" className="button small" aria-haspopup="menu" aria-expanded={open} aria-busy={busy} disabled={busy} onClick={() => setOpen(!open)}>
      {busy ? <span className="spinner export-spinner" aria-hidden /> : <Export size={16} aria-hidden />} Export <CaretDown size={13} aria-hidden />
    </button>
    {open && <div className="export-list" role="menu">
      <p className="export-group">For editing · whole recording</p>
      <button role="menuitem" disabled={!footage} onClick={() => get("xml", footage?.id, "Timeline exported. Import the .xml in Premiere Pro or DaVinci Resolve.")}>
        Premiere Pro / DaVinci Resolve<small>.xml timeline</small></button>
      <button role="menuitem" disabled={!footage} onClick={() => get("edl", footage?.id, "Edit list exported. Import the .edl next to the recording.")}>
        Any editor, incl. VEGAS<small>.edl edit list</small></button>
      <button role="menuitem" disabled={!footage} onClick={() => get("zip", footage?.id, "Package downloaded. Open HOW-TO-IMPORT.txt inside it.")}>
        Full package<small>.zip: recording, clips, subtitles, xml, edl</small></button>
      <p className="export-group">For posting · this clip</p>
      <button role="menuitem" disabled={!clip} onClick={copy}>Copy caption for TikTok / Reels<small>with required hashtags and #ad</small></button>
      <button role="menuitem" disabled={!clip?.transcriptWords?.length} onClick={() => get("srt", clip?.id, "Subtitles downloaded (.srt).")}>
        Subtitles<small>{clip?.transcriptWords?.length ? ".srt from the clip’s speech" : "no speech in this clip"}</small></button>
    </div>}
    {!open && (note || message) && <p className={message ? "export-note error" : "export-note"} role="status">{message || note}</p>}
  </div>;
}
