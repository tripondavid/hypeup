"use client";

import { SealCheck, TiktokLogo, YoutubeLogo } from "@phosphor-icons/react";
import type { VerifiedAccount } from "@contracts/types";
import { count } from "@/lib/format";

const NAME = { TIKTOK: "TikTok", YOUTUBE: "YouTube" } as const;

const audience = (account: VerifiedAccount) => {
  if (account.audience == null) return "";
  const noun = account.platform === "TIKTOK" ? "follower" : "subscriber";
  return `${count(account.audience)} ${account.audience === 1 ? noun : `${noun}s`}`;
};

/** A small check after a creator's handle when they connected TikTok or YouTube. The tooltip says which. */
export function VerifiedMark({ accounts }: { accounts?: VerifiedAccount[] }) {
  if (!accounts?.length) return null;
  const label = `Verified with ${accounts.map(account => NAME[account.platform]).join(" and ")}`;
  return <span className="verified-mark" title={label} aria-label={label} role="img">
    <SealCheck size={16} weight="fill" aria-hidden />
  </span>;
}

/** One quiet line: platform logo, handle on that platform, audience. Numbers come from the platform itself. */
export function VerifiedStats({ accounts }: { accounts?: VerifiedAccount[] }) {
  if (!accounts?.length) return null;
  return <span className="verified-stats">{accounts.map(account => {
    const Logo = account.platform === "TIKTOK" ? TiktokLogo : YoutubeLogo;
    return <span key={account.platform} title={`${NAME[account.platform]} ${account.handle}, verified`}>
      <Logo size={15} weight="fill" aria-label={NAME[account.platform]} />
      {[account.handle, audience(account)].filter(Boolean).join(" · ")}
    </span>;
  })}</span>;
}
