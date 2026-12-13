import assert from "node:assert/strict";
import { test } from "node:test";
import type { CampaignRules } from "@contracts/types";
import type { EventClip } from "@contracts/types";
import { dragSpan, resizeSpan, stackRows } from "./timeline";
import { groupBySearch } from "./clip-groups";
import { ApiError } from "./errors";
import { eventRules, freeMoney, ruleOf } from "./event-rules";
import { approval, complete, earnings, videosLeft } from "./payouts";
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

test("each rule of an event checks its own videos and pays from its own budget", async () => {
  const { api, as, asBrand, pass } = demo();
  const review = { name: "Full review", maxVideos: 1, payoutPerVideoEur: 200, rules: { ...rules, requiredHashtags: ["#Review"] } };
  const { id, extraRules } = await api.createCampaign(file, { ...event, maxVideos: 1, extraRules: [review] });
  const ruleId = extraRules![0].id;
  const money = async () => eventRules(await api.campaign(id)).map(rule => rule.escrowRemainingEur);
  assert.deepEqual(await money(), [100, 200]);

  // The second rule's hashtag is missing: rejected, though the first rule would accept it.
  as("andrei");
  const wrong = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "#VOLT #ad", ruleId });
  const right = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "VOLT #Review #ad", ruleId });
  const first = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "#VOLT #ad" });
  pass(6000);
  assert.equal((await api.submission(wrong.id)).status, "REJECTED");
  assert.equal((await api.submission(right.id)).payoutStatus, "PAID");
  assert.equal((await api.submission(first.id)).payoutStatus, "PAID");
  assert.deepEqual(await money(), [0, 0]);
  assert.equal((await api.me()).influencer?.walletBalanceEur, 270);

  // Money added to one rule can't be promised for the other.
  asBrand();
  await api.topUp(id, 200, undefined, ruleId);
  assert.deepEqual(await money(), [0, 200]);
  const offer = { campaignId: id, influencerId: "inf_maria_tiktok", offeredPayoutEur: 100, message: "" };
  await assert.rejects(api.sendOffer(offer), { code: "BUDGET_EXHAUSTED" });
  const sent = await api.sendOffer({ ...offer, ruleId });
  assert.equal(freeMoney(ruleOf(await api.campaign(id), ruleId)), 100);
  await api.withdrawOffer(sent.id);
  assert.equal(freeMoney(ruleOf(await api.campaign(id), ruleId)), 200);

  const later = await api.addRule(id, { ...review, name: "Short mention", maxVideos: 2, payoutPerVideoEur: 20 });
  assert.deepEqual(eventRules(later).map(rule => rule.budgetEur), [100, 400, 40]);
  assert.equal(later.budgetEur, 540);
});

test("a creator sees how many videos they can still be paid for", async () => {
  const { api, as, pass } = demo();
  const { id, extraRules } = await api.createCampaign(file, { ...event, extraRules: [{ name: "Full review", maxVideos: 2, payoutPerVideoEur: 50, rules }] });
  const ruleId = extraRules![0].id;
  as("andrei");
  const left = async (rule?: string) => videosLeft(await api.campaign(id), rule, await api.mySubmissions(), await api.offers());
  assert.equal((await left()).left, 1);
  await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "nothing" });
  assert.deepEqual([(await left()).left, (await left()).waiting.length], [0, 1]);
  pass(6000); // rejected: the place is free again
  assert.equal((await left()).left, 1);
  const paid = await api.submit(file, { campaignId: id, platform: "TIKTOK", caption: "#VOLT #ad" });
  pass(6000);
  assert.equal((await api.submission(paid.id)).payoutStatus, "PAID");
  assert.deepEqual([(await left()).left, (await left(ruleId)).left], [0, 1]);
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

test("Clip Studio manual clips, visibility filtering, smart edits, and AI preservation", async () => {
  const { api, as, asBrand, pass } = demo();
  const footage = await api.uploadFootage("cmp_sunwave_volt", file);
  // 1. Create a manual clip -> starts ANALYZING & PRIVATE_BRAND
  const manual = await api.createManualClip(footage.id, { startSec: 2, endSec: 12, title: "Manual drop" });
  assert.equal(manual.origin, "MANUAL");
  assert.equal(manual.visibility, "PRIVATE_BRAND");
  assert.equal(manual.status, "ANALYZING");

  // Influencer cannot see PRIVATE_BRAND or ANALYZING clips
  as("andrei");
  assert.equal((await api.clips("cmp_sunwave_volt")).length, 0);

  // Brand settles analysis after 1s -> READY with trackedBoxes & transcriptWords
  pass(1000);
  asBrand();
  const afterAnalyze = (await api.clips("cmp_sunwave_volt")).find(c => c.id === manual.id)!;
  assert.equal(afterAnalyze.status, "READY");
  assert.ok((afterAnalyze.trackedBoxes?.length ?? 0) > 0);
  assert.ok((afterAnalyze.transcriptWords?.length ?? 0) > 0);

  // Re-running AI clips preserves MANUAL clips in the same mode
  const ai = await api.makeClips(footage.id, "HIGHLIGHTS", { aspectRatio: "9:16", maxClips: 2 });
  assert.equal(ai.length, 2);
  const allBrandClips = await api.clips("cmp_sunwave_volt");
  assert.ok(allBrandClips.some(c => c.id === manual.id));
  assert.equal(allBrandClips.length, 3);

  // Hook edit & aspect change update clip
  const hooked = await api.editClip(manual.id, { hookText: "Catch the vibe", aspectRatio: "1:1" });
  assert.equal(hooked.hookText, "Catch the vibe");
  assert.equal(hooked.aspectRatio, "1:1");

  // Trim edit puts clip back in ANALYZING until settled
  const trimmed = await api.editClip(manual.id, { startSec: 4, endSec: 16 });
  assert.equal(trimmed.status, "ANALYZING");
  pass(1000);

  // Share with creators makes clip visible to influencers
  await api.setClipVisibility(manual.id, "SHARED_WITH_CREATORS");
  as("andrei");
  const infClips = await api.clips("cmp_sunwave_volt");
  assert.ok(infClips.some(c => c.id === manual.id));
});

test("clips of the same moment are grouped by what found each", () => {
  const clip = (id: string, extra: Partial<EventClip>): EventClip => ({ id, campaignId: "c", footageId: "f", title: "The drop", mode: "HIGHLIGHTS",
    reasonTag: "CROWD_PEAK", startSec: 0, endSec: 10, aspectRatio: "9:16", reframe: "CENTER_CROP", clipUrl: "", ...extra });
  const groups = groupBySearch([
    clip("manual", { origin: "MANUAL", mode: "SPONSOR" }),
    clip("crowd", {}),
    clip("logo", { mode: "SPONSOR" }),
    clip("said", { phrase: "Hype Up" }),
    clip("said again", { phrase: "hype up " }),
    clip("crowd 2", {}),
  ]);
  assert.deepEqual(groups.map(group => [group.label, group.clips.map(item => item.id)]), [
    ["Said “Hype Up”", ["said", "said again"]],
    ["Sponsor", ["logo"]],
    ["Highlights", ["crowd", "crowd 2"]],
    ["Manual", ["manual"]],
  ]);
});

test("dragging on the timeline resizes clips and selects new ones within the limits", () => {
  const clip = { startSec: 20, endSec: 30 };
  assert.deepEqual(resizeSpan(clip, "end", 42, 100), { startSec: 20, endSec: 42 });
  assert.deepEqual(resizeSpan(clip, "start", 25, 100), { startSec: 25, endSec: 30 });
  // Between half a second and 60 seconds, and inside the recording.
  assert.deepEqual(resizeSpan(clip, "end", 5, 100), { startSec: 20, endSec: 20.5 });
  assert.deepEqual(resizeSpan(clip, "start", 29.8, 100), { startSec: 29.5, endSec: 30 });
  assert.deepEqual(resizeSpan(clip, "end", 99, 100), { startSec: 20, endSec: 80 });
  assert.deepEqual(resizeSpan(clip, "end", 99, 35), { startSec: 20, endSec: 35 });
  assert.deepEqual(dragSpan(10, 22, 100), { startSec: 10, endSec: 22 });
  assert.deepEqual(dragSpan(22, 10, 100), { startSec: 10, endSec: 22 });
  assert.deepEqual(dragSpan(99.8, 100, 100), { startSec: 99.5, endSec: 100 });
  assert.deepEqual(dragSpan(0.2, 0, 100), { startSec: 0, endSec: 0.5 });
  assert.deepEqual(dragSpan(10, 95, 100), { startSec: 10, endSec: 70 });
  // Overlapping clips get rows of their own; a row is used again once it is free.
  assert.deepEqual(stackRows([{ startSec: 8, endSec: 18 }, { startSec: 0, endSec: 10 }, { startSec: 10, endSec: 20 }]), [1, 0, 0]);
});
