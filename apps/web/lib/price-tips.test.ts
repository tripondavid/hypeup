import assert from "node:assert/strict";
import test from "node:test";
import type { PriceGuide } from "@contracts/types";
import { eventTip, offerTip, size } from "./price-tips";

const guide: PriceGuide = {
  niche: "tech", events: { lowEur: 110, highEur: 205, samples: 41, brands: 11 },
  creators: [
    { minFollowers: 1000, maxFollowers: 9999, market: { offerUsd: 150, askUsd: 450 }, accepted: { lowEur: 130, highEur: 195, samples: 73, brands: 11 } },
    { minFollowers: 50000, maxFollowers: 249999, market: { offerUsd: 650, askUsd: 1500 } },
    { minFollowers: 250000, market: { offerUsd: 3000, askUsd: 4250 } },
  ],
};

test("an event's price gets a tip in both directions, and none inside the usual range", () => {
  assert.equal(eventTip(guide, 100)?.title, "This is lower than most tech events");
  assert.equal(eventTip(guide, 206)?.title, "This is higher than most tech events");
  assert.match(eventTip(guide, 100)!.text, /€110–€205/);
  for (const price of [110, 150, 205, 0, NaN]) assert.equal(eventTip(guide, price), undefined);
  assert.equal(eventTip({ creators: guide.creators }, 1), undefined); // not enough events to compare with
  assert.equal(eventTip(undefined, 1), undefined);
});

test("an offer is compared with creators of the same size", () => {
  assert.match(offerTip(guide, 5000, 100)!.title, /lower/);
  assert.match(offerTip(guide, 5000, 300)!.title, /higher/);
  assert.equal(offerTip(guide, 9999, 150), undefined);
  assert.equal(offerTip(guide, 500, 1), undefined); // smaller than every band
});

test("without enough offers it falls back to published prices, and says where they come from", () => {
  const low = offerTip(guide, 182000, 100)!;
  assert.match(low.text, /\$650/);
  assert.ok(low.source && low.basis.includes("US"));
  assert.match(offerTip(guide, 182000, 2000)!.title, /high/);
  assert.equal(offerTip(guide, 182000, 500), undefined);
  assert.match(offerTip(guide, 900000, 100)!.text, /\$3,000/);
});

test("sizes read as rounded follower bands", () => assert.deepEqual(guide.creators.map(size), ["1K–10K", "50K–250K", "250K+"]));
