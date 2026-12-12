"use client";

import { useEffect, useState } from "react";
import { TiktokLogo, YoutubeLogo } from "@phosphor-icons/react";
import { api, type PublishResult, type PublishStatus } from "@/lib/api";
import { errorText } from "@/lib/errors";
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
  const [status, setStatus] = useState<PublishStatus>();
  const send = (platform: "TIKTOK" | "YOUTUBE") => run(async () => {
    setStatus(undefined);
    setDone(await api.publish({ platform, submissionId, clipId, caption }));
  });
  // After sending, ask the platform every 4 s (for up to 2 minutes) until it is ready or failed.
  useEffect(() => {
    if (!done) return;
    let stopped = false, tries = 0;
    const check = async () => {
      if (stopped) return;
      try {
        const now = await api.publishStatus(done.platform, done.externalId);
        if (stopped) return;
        setStatus(now);
        if (now.state !== "PROCESSING") return;
      } catch (error) {
        if (!stopped) setStatus({ platform: done.platform, state: "PROCESSING", detail: "", message: errorText(error) });
      }
      if (++tries < 30) setTimeout(check, 4000);
    };
    const first = setTimeout(check, 2000);
    return () => { stopped = true; clearTimeout(first); };
  }, [done]);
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
    {status && <p className={status.state === "FAILED" ? "error" : status.state === "READY" ? "notice" : "muted"} role="status"
      title={status.detail}>{status.state === "PROCESSING" && <span className="spinner" aria-hidden />}{status.message}</p>}
    {message && <p className="error" role="alert">{message}</p>}
    {!compact && !none && <p className="muted">Nothing goes public from HypeUp: you review and post it yourself on TikTok or YouTube.</p>}
  </section>;
}
