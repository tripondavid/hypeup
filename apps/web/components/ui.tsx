"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { ArrowLeft } from "@phosphor-icons/react";
import type { Campaign, Influencer, LedgerEntry } from "@contracts/types";
import { serverUrl } from "@/lib/api";
import { eur, LEDGER, moment, type Tone } from "@/lib/format";
import { isSavedMedia, openMedia } from "@/lib/media";

export const Badge = ({ tone, children }: { tone: Tone; children: ReactNode }) => <span className={`badge ${tone}`}>{children}</span>;

export const Back = ({ href, children }: { href: string; children: ReactNode }) =>
  <Link className="back" href={href}><ArrowLeft size={14} aria-hidden /> {children}</Link>;

/** What to show while a useLoad() value isn't there yet. */
export function Waiting({ error, what = "Loading…", retry }: { error?: string; what?: string; retry?: () => void }) {
  if (!error) return <p className="loading" role="status"><span className="spinner" aria-hidden /> {what}</p>;
  return <div className="empty" role="alert"><p className="error">{error}</p>{retry && <button className="button" onClick={retry}>Try again</button>}</div>;
}

export function useMedia(url: string) {
  const [source, setSource] = useState("");
  useEffect(() => {
    if (!isSavedMedia(url)) { setSource(serverUrl(url)); return; }
    let stopped = false;
    setSource("");
    openMedia(url).then(local => { if (!stopped) setSource(local); }, () => undefined);
    return () => { stopped = true; };
  }, [url]);
  return source;
}

export function Video({ url, label, className = "video" }: { url: string; label: string; className?: string }) {
  const source = useMedia(url);
  return <video className={className} src={source || undefined} aria-label={label} controls playsInline preload="metadata" />;
}

export function Picture({ url, alt = "", onMissing }: { url: string; alt?: string; onMissing?: () => void }) {
  const source = useMedia(url);
  return source ? <img src={source} alt={alt} onError={onMissing} /> : null;
}

export const EventLogo = ({ event }: { event: Campaign }) => <span className="event-logo"><Picture url={event.logoUrl} alt={`${event.orgName} logo`} /></span>;

export function Avatar({ influencer: { id, handle, avatarUrl } }: { influencer: Influencer }) {
  const [missing, setMissing] = useState(false);
  return <span className="avatar" aria-hidden>{avatarUrl && !missing
    ? <img src={(avatarUrl === `/media/demo/avatars/${id}.png` || avatarUrl === `/demo/avatars/${id}.png`) ? `/demo/${id}.webp` : serverUrl(avatarUrl)} alt="" ref={image => { if (image?.complete && !image.naturalWidth) setMissing(true); }} onError={() => setMissing(true)} />
    : handle.replace("@", "").slice(0, 1).toUpperCase()}</span>;
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const element = useRef<HTMLDialogElement>(null);
  useEffect(() => { if (!element.current?.open) element.current?.showModal(); }, []);
  return <dialog ref={element} onClose={onClose} aria-label={title}>
    <div className="stack">
      <h2>{title}</h2>
      {children}
    </div>
  </dialog>;
}

const SAMPLE = "/demo/festival-fixture.mp4";
/** A video picker with the rehearsal recording one click away, so the stage demo never depends on finding a file. */
export function VideoPicker({ label, hint, file, onPick }: { label: string; hint?: string; file?: File; onPick: (file?: File) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState("");
  async function useSample() {
    setProblem("");
    try {
      const response = await fetch(SAMPLE);
      if (!response.ok) throw new Error();
      const sample = new File([await response.blob()], "festival-fixture.mp4", { type: "video/mp4" });
      const list = new DataTransfer();
      list.items.add(sample);
      if (input.current) input.current.files = list.files;
      onPick(sample);
    } catch { setProblem("The sample video couldn’t be loaded."); }
  }
  return <div className="stack tight">
    <label>{label}
      <input ref={input} type="file" accept="video/mp4,.mp4" required onChange={event => onPick(event.target.files?.[0])} />
      {hint && <small>{hint}</small>}
    </label>
    {!file && <button type="button" className="text-button" onClick={useSample}>Use the sample festival video</button>}
    {problem && <p className="error" role="alert">{problem}</p>}
  </div>;
}

export function Ledger({ rows, names, viewer, titles, captions }: {
  titles?: Map<string, string | undefined>; captions?: Map<string, string | undefined>;
  rows: LedgerEntry[]; names?: Map<string, string>; viewer: "BRAND" | "INFLUENCER" }) {
  return <div className="table-scroll"><table>
    <thead><tr><th>When</th><th>{viewer === "INFLUENCER" ? "Event and video" : "What"}</th><th className="amount">Amount</th></tr></thead>
    <tbody>{[...rows].reverse().sort((a, b) => b.createdAt.localeCompare(a.createdAt)).map(row => {
      const { label, sign } = LEDGER[row.type];
      const who = row.influencerId && names?.get(row.influencerId);
      return <tr key={row.id}>
        <td className="muted">{moment(row.createdAt)}</td>
        <td className={viewer === "INFLUENCER" ? "wallet-video" : undefined}>{viewer === "INFLUENCER" ? <>
          <strong>{titles?.get(row.campaignId) || "Event " + row.campaignId}</strong>
          {row.submissionId && <Link className="clamp" href={`/influencer/videos/${row.submissionId}`}>
            {captions?.get(row.submissionId) || "Video " + row.submissionId}
          </Link>}
        </> : label}{who && <span className="muted"> {who}</span>}</td>
        <td className="amount">{viewer === "INFLUENCER" ? "+" : sign}{eur(row.amountEur)}</td>
      </tr>;
    })}</tbody>
  </table></div>;
}
