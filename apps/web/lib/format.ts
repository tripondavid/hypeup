import type { AuditStatus, ClipReasonTag, LedgerEntryType, RuleKey, RuleResult, SocialPlatform, Submission } from "@contracts/types";

const locale = "en-GB";
export const eur = (value: number) => new Intl.NumberFormat(locale, {
  style: "currency", currency: "EUR", minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2,
}).format(value);
export const count = (value: number) => new Intl.NumberFormat(locale, { notation: value >= 10000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(value);
export const percent = (ratio: number) => `${(ratio * 100).toFixed(1)}%`;
export const day = (iso: string) => new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric" }).format(new Date(iso));
export const moment = (iso: string) => new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
export const clock = (seconds: number) => {
  const rounded = Math.round(seconds);
  return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, "0")}`;
};
export const cents = (value: number) => Math.round((value + Number.EPSILON) * 100) / 100;

export const PLATFORM: Record<SocialPlatform, string> = { TIKTOK: "TikTok", INSTAGRAM: "Instagram" };

export const REASON: Record<ClipReasonTag, string> = {
  CROWD_PEAK: "Crowd peak",
  SPONSOR_VISIBLE: "Sponsor visible",
  CHORUS_DROP: "Chorus or drop",
  FIREWORKS: "Fireworks",
  ARTIST_SPEECH: "Artist speaks",
  ARTIST_MOMENT: "Artist moment",
  HUMAN_CONNECTION: "Human connection",
  MEME_POTENTIAL: "Meme potential",
};

export const RULE_NAMES: Record<RuleKey, string> = {
  metrics_views: "Views and engagement",
  spoken_phrase: "Required phrase said",
  logo_visibility: "Logo visible",
  brand_mentions: "Brand mentioned",
  sentiment: "Tone about the brand",
  disclosure: "Says it’s for the campaign",
  brand_safety: "No competitors or hate speech",
  duration: "Video length",
  hashtags: "Required hashtags",
};

export const LEDGER: Record<LedgerEntryType, { label: string; sign: "" | "+" | "−" }> = {
  LOCK: { label: "Budget held", sign: "+" },
  RELEASE: { label: "Paid to influencer", sign: "−" },
  FEE: { label: "HypeUp fee", sign: "−" },
  REFUND: { label: "Refunded to brand", sign: "−" },
};

export type Tone = "good" | "bad" | "wait" | "busy" | "muted";
export const RULE_RESULT: Record<RuleResult, { label: string; tone: Tone }> = {
  PASSED: { label: "Passed", tone: "good" },
  FAILED: { label: "Failed", tone: "bad" },
  SKIPPED: { label: "Not needed", tone: "muted" },
  WAITING: { label: "Waiting", tone: "wait" },
  ERROR: { label: "Couldn’t check", tone: "wait" },
};

export const isChecking = (status: AuditStatus) => status === "PENDING" || status === "AUDITING";

/** One readable label and one next step for every state a submission can be in. */
export function submissionState(row: Submission, viewer: "BRAND" | "INFLUENCER"): { label: string; tone: Tone; hint: string } {
  const brand = viewer === "BRAND";
  switch (row.status) {
    case "PENDING": return { label: "Queued", tone: "busy", hint: "The check starts in a moment." };
    case "AUDITING": return { label: "Checking video", tone: "busy", hint: "Checking the video against the event’s rules." };
    case "AWAITING_METRICS": return {
      label: "Waiting for views", tone: "wait",
      hint: `The content passed. Views are checked again until ${row.metricsDeadline ? moment(row.metricsDeadline) : "the deadline"}.`,
    };
    case "NEEDS_REVIEW": return { label: "Needs review", tone: "wait", hint: brand
      ? "Nothing failed, but at least one rule couldn’t be checked. Watch the video, then decide. You can’t change it later."
      : "Nothing failed, but at least one rule couldn’t be checked. The brand will watch your video and decide." };
    case "REJECTED": return { label: "Not approved", tone: "bad", hint: brand ? "At least one rule failed, so the budget stays held." : "Fix the failed rules below, then send a new video." };
    case "VERIFIED":
      if (row.payoutStatus === "AWAITING_BUDGET") return { label: "Passed, not paid yet", tone: "wait", hint: brand ? "This video passed but the budget is used up. Top up to pay it." : "Your video passed. You’re paid as soon as the brand adds budget." };
      if (row.payoutStatus === "LIMIT_REACHED") return { label: "Passed, limit reached", tone: "muted", hint: brand
        ? "This influencer already has the maximum number of paid videos for the event."
        : "Your video passed, but you’ve already been paid for as many videos as this event allows each creator." };
      if (row.payoutStatus !== "PAID") return { label: "Verified", tone: "wait", hint: "Payment hasn’t been confirmed yet." };
      return { label: "Verified and paid", tone: "good", hint: brand ? "Every rule passed and the influencer was paid." : "Every rule passed and the money is in your wallet." };
  }
}
