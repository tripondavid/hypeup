import type { BlindOffer, Campaign, Submission } from "@contracts/types";
import { freeMoney, ruleOf } from "./event-rules";
import { cents, eur } from "./format";

export const FEE_PCT = 10;
export function earnings(gross: number) {
  const fee = Math.round(Math.round(gross * 100) * FEE_PCT / 100) / 100;
  return { fee, net: cents(gross - fee) };
}

export const complete = (offer: BlindOffer) => (offer.videosPaid ?? 0) >= (offer.videoCount ?? 1);

/** How many more videos a creator can be paid for under one of the event's rules. `videos` and `offers` are the creator's own. */
export function videosLeft(event: Campaign, ruleId: string | undefined, videos: Submission[], offers: BlindOffer[]) {
  const sent = videos.filter(row => row.campaignId === event.id && !row.offerId && row.ruleId === ruleId);
  const paid = sent.filter(row => row.payoutStatus === "PAID");
  // Not decided or not paid yet: they take a place too. A rejected video gives it back.
  const waiting = sent.filter(row => row.status !== "REJECTED" && row.payoutStatus !== "PAID" && row.payoutStatus !== "LIMIT_REACHED");
  const offerDone = offers.some(row => row.campaignId === event.id && row.status === "ACCEPTED" && complete(row) && row.ruleId === ruleId);
  return { left: offerDone ? 0 : Math.max(0, event.maxVideosPerInfluencer - paid.length - waiting.length), used: paid.length + waiting.length, waiting, offerDone };
}

export function approval(event: Campaign, video: Submission, videos: Submission[], offer?: BlindOffer) {
  if (event.status !== "OPEN") return { reason: "This event has ended." };
  const rule = ruleOf(event, offer ? offer.ruleId : video.ruleId);
  if (video.offerId) {
    if (!offer || offer.status !== "ACCEPTED" || complete(offer)) return { reason: "This offer is no longer payable." };
    if (Math.min(rule.committedEur, rule.escrowRemainingEur) < offer.offeredPayoutEur) {
      return { reason: "This offer’s reserved funds are unavailable." };
    }
    return { price: offer.offeredPayoutEur, note: "Reserved for this offer" };
  }

  // Every rule has its own videos and money.
  const sameRule = videos.filter(row => ruleOf(event, row.ruleId).id === rule.id);
  const paid = sameRule.filter(row => row.payoutStatus === "PAID");
  if (paid.filter(row => !row.offerId && row.influencerId === video.influencerId).length >= event.maxVideosPerInfluencer) {
    return { reason: "This creator has reached the event’s paid video limit." };
  }
  const free = freeMoney(rule);
  const price = rule.payoutPerVideoEur;
  if (free < price || paid.length >= rule.maxVideos) {
    // Older verified videos are paid automatically when funds are added.
    const queued = sameRule.filter(row => !row.offerId && row.payoutStatus === "AWAITING_BUDGET").length;
    const slots = Math.max(0, paid.length + queued + 1 - rule.maxVideos);
    const amount = Math.max(1, cents((queued + 1) * price - free));
    return {
      reason: free < price ? `${eur(free)} available · ${eur(price)} needed for this video.` : "All paid video slots are filled.",
      topUp: { amount, slots, queued },
    };
  }
  return { price, note: eur(free) + " available" };
}
