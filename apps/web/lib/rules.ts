import type { CampaignRules } from "@contracts/types";

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const DISCLOSURE = /(^|[^\p{L}\p{N}_])(#ad|#sponsored|#publicitate|#parteneriat|sponsored|partnership|publicitate|parteneriat)(?![\p{L}\p{N}_])/iu;

export const missingHashtags = (caption: string, required: string[]) => {
  const used = new Set((caption.match(/#[\p{L}\p{N}_]+/gu) ?? []).map(tag => tag.toLowerCase()));
  return required.filter(tag => !used.has(tag.toLowerCase()));
};
export const mentions = (text: string, brand: string) => brand.trim() ? (text.match(new RegExp(escape(brand.trim()), "giu")) ?? []).length : 0;
export const disclosed = (caption: string) => DISCLOSURE.test(caption);

/** What the influencer can still fix in the caption before sending. The real check runs on the server. */
export function captionHints(caption: string, rules: Pick<CampaignRules, "requiredHashtags" | "requireCampaignDisclosure">): { label: string; done: boolean }[] {
  const hints = rules.requiredHashtags.map(tag => ({ label: tag, done: missingHashtags(caption, [tag]).length === 0 }));
  if (rules.requireCampaignDisclosure) hints.push({ label: "Says it’s an ad, e.g. #ad", done: disclosed(caption) });
  return hints;
}

/** The event's rules as short sentences, for the brief. */
export function describeRules(rules: CampaignRules): string[] {
  const list = [`${rules.minDurationSec}–${rules.maxDurationSec} seconds long`];
  if (rules.requireLogoVisibility) list.push(`${rules.targetBrandName} logo visible, at least ${rules.minLogoAreaPct}% of the frame`);
  if (rules.targetProductName) list.push(`Shows ${rules.targetProductName}`);
  if (rules.requiredSpokenPhrase) list.push(`Someone says “${rules.requiredSpokenPhrase}”`);
  if (rules.minBrandMentions > 0) list.push(`Mentions ${rules.targetBrandName} at least ${rules.minBrandMentions === 1 ? "once" : `${rules.minBrandMentions} times`}`);
  if (rules.requiredHashtags.length) list.push(`Caption has ${rules.requiredHashtags.join(" ")}`);
  if (rules.requireCampaignDisclosure) list.push("Says it’s made for the campaign");
  if (rules.minViews) list.push(`Post reaches ${rules.minViews.toLocaleString("en-GB")} views`);
  if (rules.minEngagementRatio) list.push(`At least ${(rules.minEngagementRatio * 100).toFixed(1)}% engagement`);
  if (rules.blockNegativeSentiment) list.push("No negative tone about the brand");
  if (rules.bannedCompetitors.length) list.push(`Doesn’t show ${rules.bannedCompetitors.join(", ")}`);
  if (rules.blockHateSpeech) list.push("No hate speech");
  return list;
}

export function captionWithRequirements(caption: string, rules: Pick<CampaignRules, "requiredHashtags" | "requireCampaignDisclosure">) {
  const tags = new Map(missingHashtags(caption, rules.requiredHashtags).map(tag => [tag.toLowerCase(), tag]));
  const next = [caption.trimEnd(), ...tags.values()].filter(Boolean).join(" ");
  return rules.requireCampaignDisclosure && !disclosed(next) ? (next + " #ad").trimStart() : next;
}
