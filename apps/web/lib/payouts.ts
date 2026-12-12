import type { BlindOffer, Campaign, Submission } from "@contracts/types";
import { cents, eur } from "./format";

export const FEE_PCT = 10;
export function earnings(gross: number) {
  const fee = Math.round(Math.round(gross * 100) * FEE_PCT / 100) / 100;
  return { fee, net: cents(gross - fee) };
}

export const complete = (offer: BlindOffer) => (offer.videosPaid ?? 0) >= (offer.videoCount ?? 1);

export function approval(event: Campaign, video: Submission, videos: Submission[], offer?: BlindOffer) {
  if (event.status !== "OPEN") return { reason: "This event has ended." };
  if (video.offerId) {
    if (!offer || offer.status !== "ACCEPTED" || complete(offer)) return { reason: "This offer is no longer payable." };
    if (Math.min(event.committedEur, event.escrowRemainingEur) < offer.offeredPayoutEur) {
      return { reason: "This offer’s reserved funds are unavailable." };
    }
    return { price: offer.offeredPayoutEur, note: "Reserved for this offer" };
  }

  const paid = videos.filter(row => row.payoutStatus === "PAID");
  if (paid.filter(row => !row.offerId && row.influencerId === video.influencerId).length >= event.maxVideosPerInfluencer) {
    return { reason: "This creator has reached the event’s paid video limit." };
  }
  const free = cents(event.escrowRemainingEur - event.committedEur);
  const price = event.payoutPerVideoEur;
  if (free < price || paid.length >= event.maxVideos) {
    // Older verified videos are paid automatically when funds are added.
    const queued = videos.filter(row => !row.offerId && row.payoutStatus === "AWAITING_BUDGET").length;
    const slots = Math.max(0, paid.length + queued + 1 - event.maxVideos);
    const amount = Math.max(1, cents((queued + 1) * price - free));
    return {
      reason: free < price ? `${eur(free)} available · ${eur(price)} needed for this video.` : "All paid video slots are filled.",
      topUp: { amount, slots, queued },
    };
  }
  return { price, note: eur(free) + " available" };
}
