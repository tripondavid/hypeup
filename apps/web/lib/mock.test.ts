import assert from "node:assert/strict";
import { test } from "node:test";
import type { CampaignRules } from "@contracts/types";
import { ApiError } from "./errors";
import { approval, complete, earnings } from "./payouts";
import { captionWithRequirements } from "./rules";
import { MockApi } from "./mock";

function demo() {
  const saved = new Map<string, string>();
  const state = { user: "usr_brand_volt", now: Date.parse("2026-12-12T18:00:00Z") };
  const api = new MockApi(() => state.user, () => ({
    getItem: key => saved.get(key) ?? null, setItem: (key, value) => { saved.set(key, value); }, removeItem: key => { saved.delete(key); },
  }), () => state.now, async () => {});
  return {
    api, as: (user: string) => { state.user = `usr_inf_${user}`; }, pass: (ms: number) => { state.now += ms; },
    asBrand: () => { state.user = "usr_brand_volt"; },
  };
}
const file = new File(["x"], "x.mp4");
const rules: CampaignRules = {
  targetBrandName: "VOLT", minBrandMentions: 1, requireLogoVisibility: true, minLogoAreaPct: 2, blockNegativeSentiment: true, requireCampaignDisclosure: true,
  bannedCompetitors: [], blockHateSpeech: true, minDurationSec: 7, maxDurationSec: 60, requiredHashtags: ["#VOLT"],
};
const event = {
  title: "Night Stage", description: "", websiteUrl: "https://volt.example", tags: ["music" as const], maxVideos: 3, maxVideosPerInfluencer: 1,
  payoutPerVideoEur: 100, endsAt: "2026-12-20T18:00:00Z", rules,
};

test("a verified video pays 90 + 10 from the held budget, once", async () => {
  const { api, as, pass } = demo();
  const { id } = await api.createCampaign(file, event);
  as("andrei");
  const sent = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "Go #volt #ad" });
  assert.equal(await api.scorecard(sent.id), null);
  pass(1000);
  assert.equal((await api.submission(sent.id)).status, "AUDITING");
  pass(6000);
  for (let i = 0; i < 2; i++) assert.equal((await api.submission(sent.id)).payoutStatus, "PAID");
  assert.equal((await api.campaign(id)).escrowRemainingEur, 200);
  assert.equal((await api.me()).influencer?.walletBalanceEur, 90);
  assert.deepEqual((await api.ledger(id)).map(row => [row.type, row.amountEur]), [["LOCK", 300], ["RELEASE", 90], ["FEE", 10]]);
});

test("a missing hashtag or disclosure rejects the video and moves no money", async () => {
  const { api, as, pass } = demo();
  const { id } = await api.createCampaign(file, event);
  as("andrei");
  const sent = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "Great #volta night, #advice" });
  pass(6000);
  assert.equal((await api.submission(sent.id)).status, "REJECTED");
  const failed = (await api.scorecard(sent.id))!.ruleChecks.filter(row => row.result === "FAILED").map(row => row.ruleKey);
  assert.deepEqual(failed, ["disclosure", "hashtags"]);
  assert.equal((await api.campaign(id)).escrowRemainingEur, 300);
});

test("offers hold budget, refuse what doesn't fit, and set the price", async () => {
  const { api, as, pass } = demo();
  const { id } = await api.createCampaign(file, event);
  const offer = await api.sendOffer({ campaignId: id, influencerId: "inf_andrei_tiktok", offeredPayoutEur: 250, message: "" });
  const tooMuch = { campaignId: id, influencerId: "inf_maria_tiktok", offeredPayoutEur: 120, message: "" };
  await assert.rejects(api.sendOffer(tooMuch), (error: ApiError) => {
    assert.equal(error.code, "BUDGET_EXHAUSTED");
    assert.deepEqual(error.details, { freeEur: 50, neededEur: 120 });
    return true;
  });
  await api.topUp(id, 70);
  const second = await api.sendOffer(tooMuch);
  as("maria");
  await api.answerOffer(second.id, "decline");
  as("andrei");
  await api.answerOffer(offer.id, "accept");
  await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "#VOLT #ad", offerId: offer.id });
  await assert.rejects(api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "#VOLT #ad", offerId: offer.id }), { code: "OFFER_USED" });
  pass(6000);
  const after = await api.campaign(id);
  assert.deepEqual([after.escrowRemainingEur, after.committedEur], [120, 0]);
  assert.equal((await api.me()).influencer?.walletBalanceEur, 225);
});

test("a video waits for views, then for budget, and a top-up pays the oldest first", async () => {
  const { api } = demo();
  await api.recheckViews("sub_maria");
  assert.equal((await api.submission("sub_maria")).payoutStatus, "AWAITING_BUDGET");
  await api.topUp("cmp_campus_volt", 80);
  assert.equal((await api.submission("sub_vlad")).payoutStatus, "PAID");
  assert.equal((await api.submission("sub_maria")).payoutStatus, "AWAITING_BUDGET");
  await api.topUp("cmp_campus_volt", 80);
  assert.equal((await api.submission("sub_maria")).payoutStatus, "PAID");
});

test("the brand decides a video that needs review, once", async () => {
  const approved = demo().api;
  await approved.topUp("cmp_campus_volt", 80); // pays sub_vlad, who waited first
  await approved.topUp("cmp_campus_volt", 80);
  await approved.review("sub_elena", true);
  assert.equal((await approved.submission("sub_elena")).payoutStatus, "PAID");
  await assert.rejects(approved.review("sub_elena", false), { code: "NOT_IN_REVIEW" });

  const { api: rejected, as } = demo();
  const before = (await rejected.ledger("cmp_campus_volt")).length;
  await rejected.review("sub_elena", false);
  assert.equal((await rejected.submission("sub_elena")).status, "REJECTED");
  assert.equal((await rejected.ledger("cmp_campus_volt")).length, before);
  as("elena");
  await assert.rejects(rejected.review("sub_elena", true), { code: "FORBIDDEN" });
});

test("a brand withdraws an unanswered offer and gets the money back", async () => {
  const { api, as } = demo();
  const { id } = await api.createCampaign(file, event);
  const offer = await api.sendOffer({ campaignId: id, influencerId: "inf_andrei_tiktok", offeredPayoutEur: 250, message: "" });
  await api.withdrawOffer(offer.id);
  assert.equal((await api.campaign(id)).committedEur, 0);
  await assert.rejects(api.withdrawOffer(offer.id), { code: "OFFER_ANSWERED" });
  as("andrei");
  await assert.rejects(api.answerOffer(offer.id, "accept"), { code: "OFFER_ANSWERED" });
});

test("missing tags are added once, preserving existing disclosure and casing", () => {
  assert.equal(captionWithRequirements("Hi #volt", rules), "Hi #volt #ad");
  assert.equal(captionWithRequirements("Hi #Sponsored", rules), "Hi #Sponsored #VOLT");
  assert.equal(captionWithRequirements("Hi", { ...rules, requiredHashtags: ["#Ad", "#AD"] }), "Hi #AD");
});

test("rejected offer videos can be fixed and paid exactly once", async () => {
  const { api, as, pass } = demo();
  const { id } = await api.createCampaign(file, event);
  const offer = await api.sendOffer({ campaignId: id, influencerId: "inf_andrei_tiktok", offeredPayoutEur: 120, message: "" });
  as("andrei");
  await api.answerOffer(offer.id, "accept");
  const input = { campaignId: id, platform: "TIKTOK" as const, offerId: offer.id, caption: "Hi #ad" };
  const failed = await api.submit(file, input);
  pass(6000);
  assert.equal((await api.submission(failed.id)).status, "REJECTED");
  assert.equal(complete((await api.offers())[0]), false);
  await api.submit(file, { ...input, caption: captionWithRequirements(input.caption, rules) });
  pass(6000);
  assert.equal(complete((await api.offers())[0]), true);
  assert.deepEqual(earnings(120), { fee: 12, net: 108 });
  assert.equal((await api.myLedger())[0].amountEur, 108);
  await assert.rejects(api.submit(file, input), { code: "OFFER_USED" });
});

test("review checks the queue, unreserved budget, creator limits and reserved offer slots", async () => {
  const { api } = demo();
  const video = await api.submission("sub_elena");
  const campaign = await api.campaign(video.campaignId);
  const rows = await api.submissions(video.campaignId);
  assert.deepEqual(approval(campaign, video, rows).topUp, { amount: 160, slots: 2, queued: 1 });
  const held = { ...campaign, maxVideos: 3, escrowRemainingEur: 120, committedEur: 120 };
  assert.equal(approval(held, video, rows).price, undefined);
  const paid = { ...video, payoutStatus: "PAID" as const };
  assert.equal(approval({ ...held, committedEur: 0 }, video, [paid]).price, undefined);
  const offer = { id: "offer", status: "ACCEPTED" as const, offeredPayoutEur: 120, videoCount: 2, videosPaid: 1,
    influencerId: video.influencerId, influencerHandle: "@elena", campaignId: campaign.id, message: "", createdAt: campaign.createdAt };
  const reserved = { ...video, offerId: offer.id };
  assert.equal(approval(held, reserved, [paid], offer).price, 120);
  assert.equal(approval(held, reserved, [paid], { ...offer, videosPaid: 2 }).price, undefined);
});

test("analytics add up for the brand and the influencer, offline too", async () => {
  const { api, as, asBrand, pass } = demo();
  const before = await api.brandAnalytics();
  const { id } = await api.createCampaign(file, event);
  as("andrei");
  const sent = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "Go #volt #ad" });
  pass(7000);
  assert.equal((await api.submission(sent.id)).payoutStatus, "PAID");
  assert.equal((await api.mySubmissions())[0].id, sent.id);
  const mine = await api.influencerAnalytics();
  assert.equal(mine.events.find(row => row.campaignId === id)?.earnedEur, 90);
  asBrand();
  const after = await api.brandAnalytics();
  assert.equal(after.events.length, before.events.length + 1);
  const row = after.events.find(item => item.campaignId === id);
  assert.deepEqual([row?.videosPaid, row?.spentEur, row?.heldEur, row?.costPerPaidVideoEur], [1, 100, 200, 100]);
  assert.equal(after.totals.campaignId, undefined);
  assert.equal(after.totals.videosReceived, after.events.reduce((sum, item) => sum + item.videosReceived, 0));
  const week = await api.brandAnalytics({ days: 7, campaignId: id });
  assert.equal(week.timeline.length, 7);
  assert.deepEqual([week.timeline.at(-1)?.paid, week.timeline.at(-1)?.amountEur], [1, 100]);
});
