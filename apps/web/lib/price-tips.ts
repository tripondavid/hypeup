import type { CreatorPrices, PriceGuide, PriceRange } from "@contracts/types";
import { count, eur } from "./format";

/** A note for a brand whose price is outside what others usually pay. No tip = the price is in the usual range. */
export type PriceTip = { title: string; text: string; basis: string; source?: string };

const CHEERFUL = "https://www.cheerful.ai/research/influencer-rates";
const EUR_PER_USD = 0.9; // rough, only to notice prices that are far off

export const range = ({ lowEur, highEur }: PriceRange) => lowEur === highEur ? eur(lowEur) : `${eur(lowEur)}–${eur(highEur)}`;
export const size = ({ minFollowers, maxFollowers }: CreatorPrices) =>
  maxFollowers ? `${minFollowers / 1000}K–${(maxFollowers + 1) / 1000}K` : `${minFollowers / 1000}K+`;
const side = (price: number, usual: PriceRange) => price < usual.lowEur ? "lower" : price > usual.highEur ? "higher" : undefined;

/** Compares the event's price per video with other brands' events in the niche. */
export function eventTip(guide: PriceGuide | undefined, price: number): PriceTip | undefined {
  if (!guide?.niche || !guide.events || !(price > 0)) return;
  const than = side(price, guide.events);
  return than && {
    title: `This is ${than} than most ${guide.niche} events`,
    text: `Brands in this niche usually pay ${range(guide.events)} per video.`,
    basis: `Based on ${guide.events.samples} events from ${guide.events.brands} other brands.`,
  };
}

/** Compares an offer with what creators of the same size accepted or, without enough of those, with published prices. */
export function offerTip(guide: PriceGuide | undefined, followers: number, price: number): PriceTip | undefined {
  const row = guide?.creators.find(item => followers >= item.minFollowers && (!item.maxFollowers || followers <= item.maxFollowers));
  if (!guide || !row || !(price > 0)) return;
  if (row.accepted) {
    const than = side(price, row.accepted);
    return than && {
      title: `This is ${than} than creators this size usually accept`,
      text: `In ${guide.niche}, creators with ${size(row)} followers usually accept ${range(row.accepted)} per video.`,
      basis: `Based on ${row.accepted.samples} accepted offers from ${row.accepted.brands} other brands.`,
    };
  }
  const { offerUsd, askUsd } = row.market;
  const basis = "Mostly US deals, so prices here may differ.";
  if (price < offerUsd * EUR_PER_USD / 2) return { title: "This is low for a creator this size", text: `Brands typically offer around $${count(offerUsd)} per video.`, basis, source: CHEERFUL };
  if (price > askUsd * EUR_PER_USD) return { title: "This is high for a creator this size", text: `Creators this size typically ask for around $${count(askUsd)} per video.`, basis, source: CHEERFUL };
}
