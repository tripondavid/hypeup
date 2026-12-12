"use client";

import { useState } from "react";
import { TiktokLogo, YoutubeLogo } from "@phosphor-icons/react";
import { api, type PublishResult } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";

/**
 * Send a video to the creator's own TikTok (as a draft in their inbox) or YouTube (as a private upload).
 * HypeUp never posts publicly: our TikTok app is in sandbox and our Google project is in testing, so both platforms
 * keep it a draft, and the creator always makes the last step on their own account.
 */
export function SharePanel({ submissionId, clipId, caption, compact = false }: {
  submissionId?: string; clipId?: string; caption?: string; compact?: boolean;
}) {
  const { data: linked } = useLoad(async () => {
    const [tiktok, youtube] = await Promise.allSettled([api.tiktokStatus(), api.youtubeStatus()]);
    return { tiktok: tiktok.status === "fulfilled" && tiktok.value.connected, youtube: youtube.status === "fulfilled" && youtube.value.connected };
  }, "share-linked");
  const { busy, message, run } = useAction();
  const [done, setDone] = useState<PublishResult>();
  const send = (platform: "TIKTOK" | "YOUTUBE") => run(async () => {
    setDone(await api.publish({ platform, submissionId, clipId, caption }));
  });
  if (!linked) return null;
  const none = !linked.tiktok && !linked.youtube;
  return <section className={compact ? "stack tight" : "panel stack"}>
    {!compact && <h2>Post it on your channels</h2>}
    {none ? <p className="muted">Connect TikTok or YouTube on your Events page to send this video there as a draft.</p>
      : <div className="row">
        {linked.tiktok && <button className="button" disabled={busy} onClick={() => send("TIKTOK")}>
          <TiktokLogo size={17} weight="fill" aria-hidden />Send to TikTok drafts</button>}
        {linked.youtube && <button className="button" disabled={busy} onClick={() => send("YOUTUBE")}>
          <YoutubeLogo size={17} weight="fill" aria-hidden />Upload to YouTube (private)</button>}
      </div>}
    {busy && <p className="muted" role="status">Sending the video…</p>}
    {done && <p className="notice" role="status">{done.note}{done.url && <> <a href={done.url} target="_blank" rel="noreferrer">Open YouTube Studio</a></>}</p>}
    {message && <p className="error" role="alert">{message}</p>}
    {!compact && !none && <p className="muted">Nothing goes public from HypeUp: you review and post it yourself on TikTok or YouTube.</p>}
  </section>;
}
