import {
  RULE_KEYS, type AspectRatio, type AuditScorecard, type Campaign, type ClipMode, type ClipVisibility,
  type EventClip, type EventRule, type ReframeGeometry, type ReframeMethod, type RuleCheckResult, type RuleKey, type RuleResult,
  type BenchmarkRow, type BrandAnalytics, type EventResults, type PlatformAnalytics, type InfluencerAnalytics, type LedgerEntry, type RejectionReason, type Submission, type TimelinePoint,
  type Influencer, type SuggestedInfluencer, type Tag, type TrackedBoxSample, type TranscriptWord, type User,
} from "@contracts/types";
import type { AnalyzeClipInput, AnalyticsFilter, Api, EditClipInput, MakeClipsOptions, ManualClipInput, NewCampaign, NewOffer, NewRule, NewSubmission,
  PublishResult, PublishStatus, TikTokConnection, YouTubeConnection } from "./api";
import { ApiError } from "./errors";
import { freeMoney, ruleOf } from "./event-rules";
import { cents, percent, RULE_NAMES } from "./format";
import { clearMedia, saveMedia, videoLength } from "./media";
import { emv, FRAMES, LOGO_AREA, seed, type Db } from "./mock-seed";
import { approval, earnings } from "./payouts";
import { disclosed, mentions, missingHashtags } from "./rules";
import { MAX_SEC, MIN_SEC } from "./timeline";

// The whole product without a server: same rules for money and statuses as contracts/api.md.
// Caption and length checks are real. Speech, logo and view numbers are samples, and the screens say so.
const KEY = "hypeup-mock-v2";
const QUEUED_MS = 900;
const AUDIT_MS = 5000;
const DAY = 86_400_000;

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

const TAG_WORDS: [Tag, RegExp][] = [
  ["music", /music|muzic|\bdj|band|song|beat|\bdrop\b/i], ["festival", /festival/i], ["nightlife", /night|party|club|noapte|after/i],
  ["concerts", /concert|stage|\blive\b|artist|scen/i], ["lifestyle", /lifestyle|daily/i], ["fashion", /fashion|outfit/i],
  ["beauty", /beauty|makeup|skin/i], ["fitness", /fitness|\bgym|workout/i], ["sports", /sport|football|running/i],
  ["food", /food|snack|burger|restaurant/i], ["travel", /travel|beach|trip/i], ["tech", /tech|hackathon|software/i],
  ["gaming", /\bgam(e|ing)/i], ["comedy", /comedy|funny|joke/i], ["students", /student|campus|universit/i], ["family", /family|kids|famil/i],
];

export class MockApi implements Api {
  constructor(
    private readonly token: () => string | undefined,
    private readonly store: () => Store = () => localStorage,
    private readonly now: () => number = Date.now,
    private readonly wait: (ms: number) => Promise<void> = ms => new Promise(done => setTimeout(done, ms)),
  ) {}

  /** Puts the demo data back to its starting point. */
  async reset() {
    this.store().removeItem(KEY);
    await clearMedia();
  }

  private read(): Db {
    const saved = this.store().getItem(KEY);
    const db: Db = saved ? JSON.parse(saved) : seed(this.now());
    if (this.advance(db) || !saved) this.write(db);
    return db;
  }
  private write(db: Db) { this.store().setItem(KEY, JSON.stringify(db)); }
  private async query<T>(answer: (db: Db, user: User) => T, ms = 120): Promise<T> {
    await this.wait(ms);
    const db = this.read();
    const user = db.users.find(row => row.id === this.token()) ?? (this.token() === TEAM.id ? TEAM : undefined);
    if (!user) throw new ApiError(401, "UNAUTHORIZED", "Sign in to continue.");
    return answer(db, user);
  }
  private change<T>(apply: (db: Db, user: User) => T, ms = 250): Promise<T> {
    return this.query((db, user) => { const result = apply(db, user); this.write(db); return result; }, ms);
  }
  private profile(db: Db, user: User) {
    const found = db.influencers.find(row => row.userId === user.id);
    if (!found) throw new ApiError(403, "FORBIDDEN", "Only influencers can do this.");
    return found;
  }
  private stamp() { return new Date(this.now()).toISOString(); }
  private requireOpen(campaign: Campaign) {
    if (campaign.status === "CLOSED" || Date.parse(campaign.endsAt) <= this.now()) throw new ApiError(409, "EVENT_CLOSED", "This event has ended.");
  }

  async login(userId: string) {
    await this.wait(120);
    const user = this.read().users.find(row => row.id === userId) ?? (userId === TEAM.id ? TEAM : undefined);
    if (!user) throw new ApiError(404, "UNKNOWN_USER", "This account doesn’t exist.");
    return { token: user.id, user };
  }
  me() { return this.query((db, user) => ({ user, influencer: db.influencers.find(row => row.userId === user.id) })); }

  suggestTags(input: { title: string; description: string; targetAudience?: string }) {
    const text = [input.title, input.description, input.targetAudience].join(" ");
    return this.query(() => TAG_WORDS.filter(([, words]) => words.test(text)).map(([tag]) => tag).slice(0, 6));
  }

  // The offline demo has one or two brands, too few to say what a niche usually pays.
  async priceGuide(tags: Tag[]) {
    // Frozen, simulated middle halves from hypeup-demo.db. Live mode queries the price API.
    if (!tags.includes("tech")) return { creators: [] };
    return {
      niche: "tech" as const, events: {lowEur:110, highEur:205, samples:41, brands:11},
      creators: [
        { minFollowers:1000, maxFollowers:9999, market:{offerUsd:150,askUsd:450}, accepted:{lowEur:130, highEur:195, samples:73, brands:11} },
        { minFollowers:10000, maxFollowers:49999, market:{offerUsd:200,askUsd:500}, accepted:{lowEur:160, highEur:220, samples:132, brands:11} },
        { minFollowers:50000, maxFollowers:249999, market:{offerUsd:650,askUsd:1500}, accepted:{lowEur:415, highEur:735, samples:36, brands:11} },
      ],
    };
  }

  async createCampaign(logo: File, data: NewCampaign) {
    if (Date.parse(data.endsAt) <= this.now()) throw new ApiError(400, "BAD_REQUEST", "The end date must be in the future.");
    const logoUrl = await saveMedia(logo);
    return this.change((db, user) => {
      const extraRules = data.extraRules?.map(fundRule);
      const budgetEur = cents(data.maxVideos * data.payoutPerVideoEur + (extraRules ?? []).reduce((sum, rule) => sum + rule.budgetEur, 0));
      const campaign: Campaign = {
        ...data, extraRules, id: newId("camp"), brandId: user.id, orgName: user.displayName, logoUrl, status: "OPEN",
        budgetEur, escrowRemainingEur: budgetEur, committedEur: 0, createdAt: this.stamp(),
      };
      db.campaigns.unshift(campaign);
      this.record(db, campaign.id, "LOCK", budgetEur);
      return campaign;
    });
  }
  campaigns(mine = false) {
    return this.query((db, user) => db.campaigns.filter(row => mine ? row.brandId === user.id : row.status === "OPEN"));
  }
  campaign(id: string) { return this.query(db => find(db.campaigns, id, "event")); }

  async setCover(id: string, cover: File) {
    const coverUrl = await saveMedia(cover);
    return this.change((db, user) => {
      const campaign = find(db.campaigns, id, "event");
      if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      campaign.coverUrl = coverUrl;
      return campaign;
    });
  }

  addRule(id: string, data: NewRule) {
    return this.change((db, user) => {
      const campaign = find(db.campaigns, id, "event");
      if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      this.requireOpen(campaign);
      const rule = fundRule(data);
      campaign.extraRules = [...campaign.extraRules ?? [], rule];
      campaign.budgetEur = cents(campaign.budgetEur + rule.budgetEur);
      campaign.escrowRemainingEur = cents(campaign.escrowRemainingEur + rule.budgetEur);
      this.record(db, id, "LOCK", rule.budgetEur);
      return campaign;
    });
  }

  topUp(id: string, amountEur: number, addVideos?: number, ruleId?: string) {
    return this.change(db => {
      const campaign = find(db.campaigns, id, "event");
      this.requireOpen(campaign);
      if (!(amountEur > 0)) throw new ApiError(400, "BAD_REQUEST", "Enter an amount above €0.");
      campaign.budgetEur = cents(campaign.budgetEur + amountEur);
      campaign.escrowRemainingEur = cents(campaign.escrowRemainingEur + amountEur);
      const extra = ruleId ? find(campaign.extraRules ?? [], ruleId, "rule") : undefined;
      if (extra) {
        extra.budgetEur = cents(extra.budgetEur + amountEur);
        extra.escrowRemainingEur = cents(extra.escrowRemainingEur + amountEur);
      }
      const topped = extra ?? campaign;
      topped.maxVideos += addVideos ?? Math.floor(Math.round(amountEur * 100) / Math.round(topped.payoutPerVideoEur * 100));
      this.record(db, id, "LOCK", amountEur);
      db.submissions.filter(row => row.campaignId === id && row.payoutStatus === "AWAITING_BUDGET")
        .sort((a, b) => a.submittedAt.localeCompare(b.submittedAt)).forEach(row => this.pay(db, row));
      return campaign;
    });
  }

  influencers() { return this.query(db => db.influencers); }
  suggestedInfluencers(id: string) {
    return this.query(db => {
      const { tags, description, targetAudience = "" } = find(db.campaigns, id, "event");
      return db.influencers.map((influencer): SuggestedInfluencer => {
        const shared = influencer.tags.filter(tag => tags.includes(tag)).length;
        const local = `${description} ${targetAudience}`.includes(influencer.zone);
        return {
          influencer,
          // The api's formula: apps/api/hypeup_api/suggestions.py
          score: cents(shared / Math.max(1, tags.length) * 0.6 + (local ? 0.15 : 0) + Math.min(1, influencer.engagementRatio / 0.1) * 0.25),
          reasons: [`${shared} of ${tags.length} tags`, influencer.zone, `${percent(influencer.engagementRatio)} engagement`],
        };
      }).filter(row => row.influencer.tags.some(tag => tags.includes(tag))).sort((a, b) => b.score - a.score);
    });
  }

  sendOffer(offer: NewOffer) {
    return this.change(db => {
      const campaign = find(db.campaigns, offer.campaignId, "event");
      this.requireOpen(campaign);
      if (!(offer.offeredPayoutEur > 0)) throw new ApiError(400, "BAD_REQUEST", "Enter a price above €0.");
      if (db.offers.some(row => row.campaignId === offer.campaignId && row.influencerId === offer.influencerId && row.status === "PENDING")) {
        throw new ApiError(409, "OFFER_PENDING", "This influencer already has an offer waiting for this event.");
      }
      if (offer.ruleId) find(campaign.extraRules ?? [], offer.ruleId, "rule");
      const freeEur = freeMoney(ruleOf(campaign, offer.ruleId));
      if (offer.offeredPayoutEur > freeEur) {
        throw new ApiError(409, "BUDGET_EXHAUSTED", "The event’s budget is used up.", { freeEur, neededEur: offer.offeredPayoutEur });
      }
      promise(campaign, offer.ruleId, offer.offeredPayoutEur);
      const row = {
        ...offer, id: newId("offer"), influencerHandle: find(db.influencers, offer.influencerId, "influencer").handle,
        status: "PENDING" as const, createdAt: this.stamp(),
      };
      db.offers.unshift(row);
      return row;
    });
  }
  offers(campaignId?: string) {
    return this.query((db, user) => {
      const offers = user.role === "BRAND"
        ? db.offers.filter(row => (!campaignId || row.campaignId === campaignId) && db.campaigns.some(event => event.id === row.campaignId && event.brandId === user.id))
        : db.offers.filter(row => row.influencerId === this.profile(db, user).id);
      return offers.map(row => ({ ...row, videosPaid: db.submissions.filter(s => s.offerId === row.id && s.payoutStatus === "PAID").length }));
    });
  }
  answerOffer(id: string, answer: "accept" | "decline") {
    return this.change((db, user) => {
      const offer = find(db.offers, id, "offer");
      if (offer.influencerId !== this.profile(db, user).id) throw new ApiError(403, "FORBIDDEN", "This offer is for someone else.");
      if (offer.status !== "PENDING") throw new ApiError(409, "OFFER_ANSWERED", "This offer was already answered.");
      offer.status = answer === "accept" ? "ACCEPTED" : "DECLINED";
      if (answer === "decline") {
        promise(find(db.campaigns, offer.campaignId, "event"), offer.ruleId, -offer.offeredPayoutEur);
      }
      return offer;
    });
  }
  withdrawOffer(id: string) {
    return this.change((db, user) => {
      const offer = find(db.offers, id, "offer"), campaign = find(db.campaigns, offer.campaignId, "event");
      if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      if (offer.status !== "PENDING") throw new ApiError(409, "OFFER_ANSWERED", "This offer was already answered.");
      offer.status = "WITHDRAWN";
      promise(campaign, offer.ruleId, -offer.offeredPayoutEur);
      return offer;
    });
  }

  async submit(video: File, data: NewSubmission) {
    const duration = await videoLength(video);
    const videoUrl = await saveMedia(video);
    return this.change((db, user) => {
      const influencer = this.profile(db, user);
      const event = find(db.campaigns, data.campaignId, "event");
      this.requireOpen(event);
      // A video for an offer follows the offer's rule.
      const ruleId = data.offerId ? db.offers.find(row => row.id === data.offerId)?.ruleId : data.ruleId;
      if (ruleId) find(event.extraRules ?? [], ruleId, "rule");
      if (data.offerId && !db.offers.some(row => row.id === data.offerId && row.influencerId === influencer.id
        && row.campaignId === data.campaignId && row.status === "ACCEPTED")) {
        throw new ApiError(409, "OFFER_NOT_ACCEPTED", "Accept the offer before sending a video for it.");
      }
      if (data.offerId && db.submissions.some(row => row.offerId === data.offerId && row.status !== "REJECTED")) throw new ApiError(409, "OFFER_USED", "You already sent a video for this offer.");
      const row: Submission = { ...data, ruleId, id: newId("sub"), influencerId: influencer.id, videoUrl, submittedAt: this.stamp(), status: "PENDING" };
      db.submissions.unshift(row);
      db.durations[row.id] = duration;
      return row;
    });
  }
  submission(id: string) { return this.query(db => find(db.submissions, id, "video")); }
  scorecard(id: string) { return this.query(db => db.scorecards.find(row => row.submissionId === id) ?? null); }
  submissions(campaignId: string) { return this.query(db => db.submissions.filter(row => row.campaignId === campaignId)); }

  recheckViews(id: string) {
    return this.change(db => {
      const row = find(db.submissions, id, "video");
      if (row.status !== "AWAITING_METRICS") throw new ApiError(409, "NOT_WAITING", "This video isn’t waiting for views.");
      const card = db.scorecards.find(entry => entry.submissionId === id)!;
      const needed = ruleOf(find(db.campaigns, row.campaignId, "event"), row.ruleId).rules.minViews ?? 0;
      const views = Math.round(needed * 1.28), likes = Math.round(views * 0.071), comments = Math.round(views * 0.004);
      Object.assign(card, {
        status: "VERIFIED", emvEur: emv(card.platform, views, likes, comments),
        metrics: { ...card.metrics, views, likes, comments, engagementRatio: 0.075, measuredAt: this.stamp() },
        ruleChecks: card.ruleChecks.map(check => check.ruleKey === "metrics_views"
          ? { ...check, result: "PASSED", evidence: `${views.toLocaleString("en-GB")} views, ${needed.toLocaleString("en-GB")} needed` } : check),
      } satisfies Partial<AuditScorecard>);
      row.status = "VERIFIED";
      delete row.metricsDeadline;
      this.pay(db, row);
      return row;
    }, 900);
  }

  review(id: string, approve: boolean) {
    return this.change((db, user) => {
      const row = find(db.submissions, id, "video");
      if (find(db.campaigns, row.campaignId, "event").brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      if (row.status !== "NEEDS_REVIEW") throw new ApiError(409, "NOT_IN_REVIEW", "This video doesn’t need a review.");
      const card = db.scorecards.find(entry => entry.submissionId === id)!;
      const result: RuleResult = approve ? "PASSED" : "FAILED";
      card.ruleChecks = card.ruleChecks.map(check => check.result === "ERROR"
        ? { ...check, result, evidence: `${approve ? "Approved" : "Rejected"} by the brand after manual review (${check.evidence})` } : check);
      row.status = card.status = approve ? "VERIFIED" : "REJECTED";
      if (approve) this.pay(db, row);
      return row;
    });
  }

  ledger(campaignId: string) { return this.query(db => db.ledger.filter(row => row.campaignId === campaignId)); }
  myLedger() {
    return this.query((db, user) => db.ledger.filter(row => row.type === "RELEASE" && row.influencerId === this.profile(db, user).id));
  }

  exportClips(): Promise<void> {
    return this.query(() => { throw new ApiError(503, "NEEDS_SERVER", "Exports are made by the HypeUp server. They aren’t available in offline mode."); });
  }

  platformAnalytics(filter: AnalyticsFilter = {}) {
    return this.query((db, user): PlatformAnalytics => {
      if (user.role !== "ADMIN") throw new ApiError(403, "FORBIDDEN", "Only the HypeUp team can see platform analytics.");
      const since = sinceDay(this.now(), filter.days);
      const all = summarize(db, db.campaigns, true, since);
      const videos = db.submissions.filter(row => !since || row.submittedAt >= since);
      const money = db.ledger.filter(row => !since || row.createdAt >= since);
      const sum = (rows: LedgerEntry[], type: string) => cents(rows.filter(row => row.type === type).reduce((total, row) => total + row.amountEur, 0));
      const paid = new Set(money.filter(row => row.type === "RELEASE").map(row => row.submissionId));
      const passed = videos.filter(row => row.status === "VERIFIED").length;
      const decided = passed + all.videosRejected;
      const tags = [...new Set([...db.campaigns.flatMap(row => row.tags), ...db.influencers.flatMap(row => row.tags)])]
        .map(tag => ({ tag, events: db.campaigns.filter(row => row.tags.includes(tag)).length, creators: db.influencers.filter(row => row.tags.includes(tag)).length }))
        .sort((a, b) => b.events + b.creators - a.events - a.creators).slice(0, 6);
      return {
        brands: db.users.filter(row => row.role === "BRAND").length, creators: db.influencers.length, events: db.campaigns.length,
        openEvents: db.campaigns.filter(row => row.status === "OPEN").length,
        videosReceived: all.videosReceived, videosPaid: all.videosPaid, videosRejected: all.videosRejected, videosWaiting: all.videosWaiting,
        ...(decided && { passRatePct: Math.round(1000 * passed / decided) / 10 }), ...(all.avgCheckSec !== undefined && { avgCheckSec: all.avgCheckSec }),
        budgetEur: sum(db.ledger, "LOCK"), heldEur: all.heldEur, paidToCreatorsEur: sum(money, "RELEASE"), feesEur: sum(money, "FEE"),
        refundedEur: sum(db.ledger, "REFUND"), clips: all.clips, recordings: all.recordings,
        topRejectionReasons: all.topRejectionReasons, topTags: tags,
        platforms: (["TIKTOK", "INSTAGRAM"] as const).map(platform => ({ platform,
          creators: db.influencers.filter(row => row.platform === platform).length, videos: videos.filter(row => row.platform === platform).length })),
        data: { accounts: db.users.length, creatorProfiles: db.influencers.length, events: db.campaigns.length, offers: db.offers.length,
          videos: db.submissions.length, scorecards: db.scorecards.length, transcripts: db.scorecards.filter(card => card.transcript).length,
          recordings: db.footage.length, clips: db.clips.length, ledgerRows: db.ledger.length, storageMb: 0 },
        timeline: timeline(this.now(), videos, money.filter(row => row.type === "FEE"), paid, filter.days),
        ...rankings(db, videos, money, paid),
        ...business(db, videos, money, paid, since),
        benchmarks: benchmarks(db, videos, money, paid, 5), benchmarkMinCreators: 5,
      };
    });
  }

  mySubmissions() {
    return this.query((db, user) => {
      const me = this.profile(db, user).id;
      return db.submissions.filter(row => row.influencerId === me).sort((a, b) => b.submittedAt.localeCompare(a.submittedAt));
    });
  }

  brandAnalytics(filter: AnalyticsFilter = {}) {
    return this.query((db, user): BrandAnalytics => {
      let mine = db.campaigns.filter(row => row.brandId === user.id).sort((a, b) => b.createdAt.localeCompare(a.createdAt));
      if (filter.campaignId) {
        mine = mine.filter(row => row.id === filter.campaignId);
        if (!mine.length) throw new ApiError(404, "NOT_FOUND", "Event not found.");
      }
      const since = sinceDay(this.now(), filter.days);
      const ids = new Set(mine.map(row => row.id));
      const videos = db.submissions.filter(row => ids.has(row.campaignId) && (!since || row.submittedAt >= since));
      const money = db.ledger.filter(row => ids.has(row.campaignId) && (row.type === "RELEASE" || row.type === "FEE") && (!since || row.createdAt >= since));
      const paid = new Set(money.filter(row => row.type === "RELEASE").map(row => row.submissionId));
      return {
        totals: summarize(db, mine, true, since), events: mine.map(campaign => summarize(db, [campaign], false, since)),
        timeline: timeline(this.now(), videos, money, paid, filter.days),
      };
    });
  }

  influencerAnalytics(filter: AnalyticsFilter = {}) {
    return this.query((db, user): InfluencerAnalytics => {
      const me = this.profile(db, user).id;
      const since = sinceDay(this.now(), filter.days);
      const inScope = (campaignId: string) => !filter.campaignId || campaignId === filter.campaignId;
      const videos = db.submissions.filter(row => row.influencerId === me && inScope(row.campaignId) && (!since || row.submittedAt >= since));
      const releases = db.ledger.filter(row => row.type === "RELEASE" && row.influencerId === me && inScope(row.campaignId)
        && (!since || row.createdAt >= since) && videos.some(video => video.id === row.submissionId));
      const paid = new Set(releases.map(row => row.submissionId));
      const rejected = videos.filter(row => row.status === "REJECTED");
      const passed = videos.filter(row => row.status === "VERIFIED");
      const earned = cents(releases.reduce((sum, row) => sum + row.amountEur, 0));
      const decided = passed.length + rejected.length;
      const { views, emvEur } = reach(db, paid);
      const latest = new Map<string, string>();
      for (const row of videos) if ((latest.get(row.campaignId) ?? "") < row.submittedAt) latest.set(row.campaignId, row.submittedAt);
      return {
        earnedEur: earned, videosSent: videos.length, videosPaid: paid.size, videosRejected: rejected.length,
        videosWaiting: Math.max(0, videos.length - paid.size - rejected.length),
        videosAwaitingBudget: passed.filter(row => row.payoutStatus === "AWAITING_BUDGET").length,
        ...(decided && { passRatePct: Math.round(1000 * passed.length / decided) / 10 }),
        ...(paid.size && { avgEarnedPerPaidVideoEur: cents(earned / paid.size) }),
        topRejectionReasons: reasons(db, rejected), ...(views !== undefined && { views }), emvEur,
        events: [...latest.keys()].sort((a, b) => latest.get(b)!.localeCompare(latest.get(a)!)).map(campaignId => ({
          campaignId, title: db.campaigns.find(row => row.id === campaignId)?.title ?? campaignId,
          videosSent: videos.filter(row => row.campaignId === campaignId).length,
          videosPaid: videos.filter(row => row.campaignId === campaignId && paid.has(row.id)).length,
          videosRejected: rejected.filter(row => row.campaignId === campaignId).length,
          earnedEur: cents(releases.filter(row => row.campaignId === campaignId).reduce((sum, row) => sum + row.amountEur, 0)),
        })),
        timeline: timeline(this.now(), videos, releases, paid, filter.days),
      };
    });
  }

  footage(campaignId: string) {
    return this.query((db, user) => {
      if (find(db.campaigns, campaignId, "event").brandId !== user.id) {
        throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      }
      return db.footage.filter(row => row.campaignId === campaignId).reverse();
    });
  }
  async uploadFootage(campaignId: string, video: File) {
    const durationSec = await videoLength(video);
    const videoUrl = await saveMedia(video);
    return this.change((db, user) => {
      if (find(db.campaigns, campaignId, "event").brandId !== user.id) {
        throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      }
      const row = { id: newId("foot"), campaignId, videoUrl, durationSec, uploadedAt: this.stamp() };
      db.footage.push(row);
      return row;
    });
  }
  makeClips(footageId: string, mode: ClipMode, options: MakeClipsOptions = {}) {
    return this.change((db, user) => {
      const footage = find(db.footage, footageId, "footage");
      const campaign = find(db.campaigns, footage.campaignId, "event");
      if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      const aspectRatio: AspectRatio = options.aspectRatio ?? "9:16";
      const maxClips = Math.max(1, Math.min(6, options.maxClips ?? 3));
      // Preserve MANUAL clips even for the same footage + mode.
      db.clips = db.clips.filter(row => !(row.footageId === footageId && row.mode === mode && row.origin !== "MANUAL"));
      // Cut from the rehearsal video in advance.
      const cuts: [file: string, tag: EventClip["reasonTag"], title: string, startSec: number, reason: string][] = mode === "SPONSOR"
        ? [
          ["sponsor-1", "SPONSOR_VISIBLE", "VOLT on the stage screen", 18.5, "The VOLT logo glides across the main stage screen."],
          ["highlight-1", "CROWD_PEAK", "Stage banner & crowd cheer", 6, "Fans cheer under the lit VOLT stage banner."],
        ]
        : [
          ["highlight-1", "CROWD_PEAK", "The loudest moment", 18.5, "150,000 fans erupt as the beat hits."],
          ["highlight-2", "CHORUS_DROP", "The first drop", 6, "The music drops for the first time under bright pyro."],
          ["highlight-3", "ARTIST_MOMENT", "The closing moment", 36, "The show reaches its emotional closing moment."],
        ];
      const clips = cuts.slice(0, maxClips).map(([file, reasonTag, title, startSec, reason]): EventClip => {
        const endSec = Math.min(footage.durationSec, startSec + 12);
        const span = Math.max(MIN_SEC, endSec - startSec);
        const reframe: ReframeMethod = mode === "SPONSOR" ? "LOGO_AWARE_CROP" : aspectRatio === "9:16" ? "FIT_BLUR_PAD" : "CENTER_CROP";
        const analysis = mockClipAnalysis(campaign.rules.targetBrandName, span, aspectRatio, reframe, mode);
        return {
          id: newId("clip"), campaignId: campaign.id, footageId, title, mode, reasonTag,
          startSec, endSec, reason, ...(options.phrase && { phrase: options.phrase }),
          aspectRatio, reframe, clipUrl: `/demo/${file}.mp4`,
          origin: "AI", status: "READY", visibility: "SHARED_WITH_CREATORS",
          ...analysis,
        };
      });
      db.clips.push(...clips);
      return clips;
    }, 1200);
  }
  createManualClip(footageId: string, body: ManualClipInput) {
    return this.change((db, user) => {
      const footage = find(db.footage, footageId, "footage");
      const campaign = find(db.campaigns, footage.campaignId, "event");
      if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "Only the event’s brand can do this.");
      const duration = body.endSec - body.startSec;
      if (body.startSec < 0 || body.endSec <= body.startSec || body.endSec > footage.durationSec + 0.05 || duration < MIN_SEC - 0.05 || duration > MAX_SEC + 0.05) {
        throw new ApiError(422, "VALIDATION_ERROR", `Manual clips must fit within the footage and stay ${MIN_SEC}–${MAX_SEC} s long.`);
      }
      const mode: ClipMode = body.mode ?? "HIGHLIGHTS";
      const aspectRatio: AspectRatio = body.aspectRatio ?? "9:16";
      const id = newId("clip");
      const clip: EventClip = {
        id, campaignId: campaign.id, footageId: footage.id,
        title: (body.title ?? "").trim() || `Manual clip (${body.startSec.toFixed(1)}s–${body.endSec.toFixed(1)}s)`,
        mode, reasonTag: mode === "SPONSOR" ? "SPONSOR_VISIBLE" : "HUMAN_CONNECTION",
        reason: "Added manually in Clip Studio",
        startSec: Math.round(body.startSec * 1000) / 1000,
        endSec: Math.round(body.endSec * 1000) / 1000,
        ...(body.hookText?.trim() && { hookText: body.hookText.trim() }),
        aspectRatio, reframe: "CENTER_CROP", clipUrl: `/demo/${mode === "SPONSOR" ? "sponsor-1" : "highlight-1"}.mp4`,
        origin: "MANUAL", status: body.autoAnalyze === false ? "RENDERING" : "ANALYZING", visibility: "PRIVATE_BRAND",
      };
      db.clips.push(clip);
      db.clipJobs = db.clipJobs ?? {};
      db.clipJobs[id] = { readyAt: this.now() + 900 };
      return clip;
    });
  }
  analyzeClip(clipId: string, body: AnalyzeClipInput = {}) {
    return this.change((db, user) => {
      const clip = find(db.clips, clipId, "clip");
      if (find(db.campaigns, clip.campaignId, "event").brandId !== user.id) {
        throw new ApiError(403, "FORBIDDEN", "This clip belongs to another brand's event");
      }
      clip.status = "ANALYZING";
      db.clipJobs = db.clipJobs ?? {};
      db.clipJobs[clip.id] = { readyAt: this.now() + 900, reframeOverride: body.reframeOverride };
      return clip;
    });
  }
  clips(campaignId: string) {
    return this.query((db, user) => {
      const campaign = find(db.campaigns, campaignId, "event");
      const rows = db.clips.filter(row => row.campaignId === campaignId);
      if (user.role === "BRAND") {
        if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "This event belongs to another brand.");
        return rows;
      }
      return rows.filter(row => row.visibility !== "PRIVATE_BRAND" && (row.status ?? "READY") === "READY");
    });
  }
  editClip(id: string, change: EditClipInput) {
    return this.change((db, user) => {
      const clip = find(db.clips, id, "clip");
      const campaign = find(db.campaigns, clip.campaignId, "event");
      if (campaign.brandId !== user.id) throw new ApiError(403, "FORBIDDEN", "This clip belongs to another brand's event");
      const footage = db.footage.find(row => row.id === clip.footageId);
      const nextStart = change.startSec ?? clip.startSec;
      const nextEnd = change.endSec ?? clip.endSec;
      const duration = nextEnd - nextStart;
      if (nextStart < 0 || nextEnd <= nextStart || duration < MIN_SEC - 0.05 || duration > MAX_SEC + 0.05) {
        throw new ApiError(422, "VALIDATION_ERROR", `Clips must stay ${MIN_SEC}–${MAX_SEC} s long.`);
      }
      if (footage && nextEnd > footage.durationSec + 0.05) {
        throw new ApiError(400, "BAD_REQUEST", "The clip cannot end after the footage.");
      }
      const trimChanged = Math.abs(nextStart - clip.startSec) > 0.05 || Math.abs(nextEnd - clip.endSec) > 0.05;
      if (change.title !== undefined && change.title.trim()) clip.title = change.title.trim();
      if (change.reason !== undefined) clip.reason = change.reason.trim() || undefined;
      if (change.hookText !== undefined) clip.hookText = change.hookText.trim() || undefined;
      if (change.aspectRatio !== undefined) clip.aspectRatio = change.aspectRatio;
      if (change.reframe !== undefined) clip.reframe = change.reframe;
      clip.startSec = Math.round(nextStart * 1000) / 1000;
      clip.endSec = Math.round(nextEnd * 1000) / 1000;
      if (trimChanged && change.reanalyze !== false) {
        clip.status = "ANALYZING";
        db.clipJobs = db.clipJobs ?? {};
        db.clipJobs[clip.id] = { readyAt: this.now() + 900, reframeOverride: change.reframe };
      } else if (change.aspectRatio !== undefined || change.reframe !== undefined || trimChanged) {
        const span = Math.max(MIN_SEC, clip.endSec - clip.startSec);
        const reframe = change.reframe ?? clip.reframe;
        clip.reframe = reframe;
        clip.reframeGeometry = mockReframeGeometry(span, clip.aspectRatio, reframe);
      }
      return clip;
    }, 350);
  }
  setClipVisibility(clipId: string, visibility: ClipVisibility) {
    return this.change((db, user) => {
      const clip = find(db.clips, clipId, "clip");
      if (find(db.campaigns, clip.campaignId, "event").brandId !== user.id) {
        throw new ApiError(403, "FORBIDDEN", "This clip belongs to another brand's event");
      }
      clip.visibility = visibility;
      return clip;
    });
  }

  deleteClip(id: string) {
    return this.change((db, user) => {
      const clip = find(db.clips, id, "clip");
      if (find(db.campaigns, clip.campaignId, "event").brandId !== user.id) {
        throw new ApiError(403, "FORBIDDEN", "This clip belongs to another brand's event");
      }
      db.clips = db.clips.filter(row => row.id !== id);
      if (db.clipJobs) delete db.clipJobs[id];
    });
  }

  private record(db: Db, campaignId: string, type: "LOCK" | "RELEASE" | "FEE", amountEur: number, submission?: Submission) {
    db.ledger.push({
      id: newId("led"), campaignId, type, amountEur, createdAt: this.stamp(),
      ...(submission && { submissionId: submission.id }), ...(type === "RELEASE" && submission && { influencerId: submission.influencerId }),
    });
  }

  private pay(db: Db, row: Submission) {
    if (db.ledger.some(entry => entry.type === "RELEASE" && entry.submissionId === row.id)) return;
    const campaign = find(db.campaigns, row.campaignId, "event");
    const offer = db.offers.find(entry => entry.id === row.offerId);
    const videos = db.submissions.filter(other => other.campaignId === row.campaignId);
    const check = approval(campaign, row, videos, offer);
    if (!check.price) { row.payoutStatus = check.topUp ? "AWAITING_BUDGET" : "LIMIT_REACHED"; return; }
    const price = check.price;
    const { fee, net } = earnings(price);
    const extra = campaign.extraRules?.find(rule => rule.id === (offer ? offer.ruleId : row.ruleId));
    campaign.escrowRemainingEur = cents(campaign.escrowRemainingEur - price);
    if (extra) extra.escrowRemainingEur = cents(extra.escrowRemainingEur - price);
    if (offer) promise(campaign, offer.ruleId, -price);
    const influencer = find(db.influencers, row.influencerId, "influencer");
    influencer.walletBalanceEur = cents(influencer.walletBalanceEur + net);
    this.record(db, campaign.id, "RELEASE", net, row);
    this.record(db, campaign.id, "FEE", fee, row);
    row.payoutStatus = "PAID";
    const card = db.scorecards.find(entry => entry.submissionId === row.id);
    if (card) Object.assign(card, { payoutGrossEur: price, feeEur: fee, payoutReleasedEur: net });
  }

  /** Audits finish on the clock, so a reload or a second tab sees the same progress. */
  private advance(db: Db) {
    let changed = false;
    for (const row of db.submissions) {
      if (row.status !== "PENDING" && row.status !== "AUDITING") continue;
      const age = this.now() - Date.parse(row.submittedAt);
      if (age >= AUDIT_MS) { this.audit(db, row); changed = true; }
      else if (age >= QUEUED_MS && row.status === "PENDING") { row.status = "AUDITING"; changed = true; }
    }
    if (db.clipJobs) {
      for (const [clipId, job] of Object.entries(db.clipJobs)) {
        if (this.now() < job.readyAt) continue;
        const clip = db.clips.find(entry => entry.id === clipId);
        if (clip) {
          const campaign = db.campaigns.find(entry => entry.id === clip.campaignId);
          const brandName = campaign?.rules.targetBrandName ?? "VOLT";
          const span = Math.max(MIN_SEC, clip.endSec - clip.startSec);
          const reframe = job.reframeOverride ?? (clip.reframe === "CENTER_CROP" && clip.aspectRatio === "9:16"
            ? "LOGO_AWARE_CROP" : clip.reframe);
          Object.assign(clip, {
            status: "READY" as const,
            reframe,
            reasonTag: clip.mode === "SPONSOR" ? "SPONSOR_VISIBLE" : "HUMAN_CONNECTION",
            reason: `Crowd reacts as ${brandName} signage holds frame across ${span.toFixed(1)}s`,
            ...mockClipAnalysis(brandName, span, clip.aspectRatio, reframe, clip.mode),
          });
        }
        delete db.clipJobs[clipId];
        changed = true;
      }
    }
    return changed;
  }

  private audit(db: Db, row: Submission) {
    const campaign = find(db.campaigns, row.campaignId, "event");
    const influencer = find(db.influencers, row.influencerId, "influencer");
    const { rules } = ruleOf(campaign, row.ruleId);
    const brand = rules.targetBrandName;
    const duration = db.durations[row.id];
    const transcript = `Suntem la ${campaign.title} cu ${brand}! ${rules.requiredSpokenPhrase ?? "Energia e la maximum în seara asta."}`;
    const missing = missingHashtags(row.caption, rules.requiredHashtags);
    const inCaption = mentions(row.caption, brand), spoken = mentions(transcript, brand);
    const competitor = rules.bannedCompetitors.find(name => mentions(row.caption, name));
    const views = !row.postUrl ? null : rules.minViews ? Math.round(rules.minViews * 0.62) : influencer.avgViews;
    const likes = views && Math.round(views * 0.071), comments = views && Math.round(views * 0.004);
    const verdict = (ok: boolean): RuleResult => ok ? "PASSED" : "FAILED";
    const checks: Record<RuleKey, [RuleResult, string]> = {
      metrics_views: !row.postUrl ? ["SKIPPED", "No public post yet"] : !rules.minViews ? ["SKIPPED", "No minimum set"]
        : ["WAITING", `${views?.toLocaleString("en-GB")} of ${rules.minViews.toLocaleString("en-GB")} views so far`],
      spoken_phrase: rules.requiredSpokenPhrase ? ["PASSED", `Said “${rules.requiredSpokenPhrase}” at 0:04`] : ["SKIPPED", "No phrase required"],
      logo_visibility: rules.requireLogoVisibility
        ? [verdict(LOGO_AREA >= rules.minLogoAreaPct), `${brand} seen in 2 of 3 frames, ${LOGO_AREA}% of the screen, ${rules.minLogoAreaPct}% needed`]
        : ["SKIPPED", "Logo not required"],
      brand_mentions: rules.minBrandMentions
        ? [verdict(inCaption + spoken >= rules.minBrandMentions), `${spoken}× in speech, ${inCaption}× in the caption, ${rules.minBrandMentions} needed`]
        : ["SKIPPED", "No mention required"],
      sentiment: rules.blockNegativeSentiment ? ["PASSED", "Positive and energetic"] : ["SKIPPED", "Not required"],
      disclosure: rules.requireCampaignDisclosure
        ? [verdict(disclosed(row.caption)), disclosed(row.caption) ? "The caption says it’s an ad" : "Nothing in the caption says it’s an ad"]
        : ["SKIPPED", "Not required"],
      brand_safety: [verdict(!competitor), competitor ? `The caption mentions ${competitor}` : "Nothing banned found"],
      duration: [verdict(duration >= rules.minDurationSec && duration <= rules.maxDurationSec), `${duration.toFixed(0)} s, ${rules.minDurationSec}–${rules.maxDurationSec} s allowed`],
      hashtags: !rules.requiredHashtags.length ? ["SKIPPED", "No hashtags required"]
        : missing.length ? ["FAILED", `Missing ${missing.join(", ")}`] : ["PASSED", `Caption has ${rules.requiredHashtags.join(", ")}`],
    };
    const ruleChecks = RULE_KEYS.map((ruleKey): RuleCheckResult => ({ ruleKey, label: RULE_NAMES[ruleKey], result: checks[ruleKey][0], evidence: checks[ruleKey][1] }));
    const results = ruleChecks.map(check => check.result);
    row.status = results.includes("FAILED") ? "REJECTED" : results.includes("WAITING") ? "AWAITING_METRICS" : "VERIFIED";
    if (row.status === "AWAITING_METRICS") {
      row.metricsDeadline = new Date(Math.min(Date.parse(row.submittedAt) + 5 * DAY, Date.parse(campaign.endsAt))).toISOString();
    }
    db.scorecards.push({
      submissionId: row.id, campaignId: campaign.id, influencerId: influencer.id, influencerHandle: influencer.handle, platform: row.platform,
      videoUrl: row.videoUrl, caption: row.caption, status: row.status, pipelineMode: "TRANSCRIPT_TARGETED",
      metrics: { views, likes, comments, durationSec: duration, engagementRatio: views ? 0.075 : null, fraudSuspected: false, ...(views !== null && { measuredAt: this.stamp() }) },
      transcript, sentiment: "POSITIVE", ruleChecks, auditedFrames: FRAMES, avgLogoAreaPct: LOGO_AREA, emvEur: emv(row.platform, views, likes, comments),
      payoutGrossEur: 0, feeEur: 0, payoutReleasedEur: 0, auditCostUsd: 0, latencyMs: AUDIT_MS, auditedAt: this.stamp(),
    });
    if (row.status === "VERIFIED") this.pay(db, row);
  }

  // TikTok sign-in needs the real api and TikTok's servers; offline mode only says so.
  tiktokStatus() { return this.query((): TikTokConnection => ({ connected: false })); }
  tiktokStart(): Promise<{ authorizeUrl: string }> {
    return this.query(() => { throw new ApiError(503, "OAUTH_NOT_CONFIGURED", "Connecting TikTok needs the live server. It isn’t available in offline mode."); });
  }
  tiktokDisconnect() { return this.query((): TikTokConnection => ({ connected: false })); }
  youtubeStatus() { return this.query((): YouTubeConnection => ({ connected: false })); }
  youtubeStart(): Promise<{ authorizeUrl: string }> {
    return this.query(() => { throw new ApiError(503, "OAUTH_NOT_CONFIGURED", "Connecting YouTube needs the live server. It isn’t available in offline mode."); });
  }
  youtubeDisconnect() { return this.query((): YouTubeConnection => ({ connected: false })); }
  authConfig() { return Promise.resolve({ clerk: false, demoLogin: true, syntheticDemo: false }); }
  publishStatus(): Promise<PublishStatus> {
    return this.query(() => { throw new ApiError(503, "OAUTH_NOT_CONFIGURED", "Checking TikTok or YouTube needs the live server."); });
  }
  publish(): Promise<PublishResult> {
    return this.query(() => { throw new ApiError(503, "OAUTH_NOT_CONFIGURED", "Posting to TikTok or YouTube needs the live server."); });
  }
  onboard(): Promise<{ user: User; influencer?: Influencer }> {
    return Promise.reject(new ApiError(503, "CLERK_NOT_AVAILABLE", "Creating an account needs the live server."));
  }
}

const fundRule = (rule: NewRule): EventRule => {
  const budgetEur = cents(rule.maxVideos * rule.payoutPerVideoEur);
  return { ...rule, id: newId("rule"), budgetEur, escrowRemainingEur: budgetEur, committedEur: 0 };
};
/** Sets money aside for an offer, or frees it with a negative amount: on the event's total and on the offer's rule. */
function promise(campaign: Campaign, ruleId: string | undefined, amountEur: number) {
  campaign.committedEur = cents(campaign.committedEur + amountEur);
  const rule = campaign.extraRules?.find(row => row.id === ruleId);
  if (rule) rule.committedEur = cents(rule.committedEur + amountEur);
}
const newId = (kind: string) => `${kind}_${crypto.randomUUID().slice(0, 8)}`;

function mockReframeGeometry(spanSec: number, aspectRatio: AspectRatio, method: ReframeMethod): ReframeGeometry {
  const srcWidth = 1280, srcHeight = 720;
  const [dstWidth, dstHeight] = aspectRatio === "1:1" ? [720, 720] : aspectRatio === "16:9" ? [1280, 720] : [720, 1280];
  const targetRatio = dstWidth / dstHeight;
  const cw = method === "FIT_BLUR_PAD" ? srcWidth : Math.min(srcWidth, Math.round(srcHeight * targetRatio));
  const ch = srcHeight;
  const maxX = Math.max(0, srcWidth - cw);
  const steps = Math.max(2, Math.min(6, Math.round(spanSec / 2) + 1));
  const cropTrack = Array.from({ length: steps }, (_, i) => {
    const progress = steps > 1 ? i / (steps - 1) : 0;
    const x = method === "FIT_BLUR_PAD" ? 0 : Math.round(maxX * (0.25 + 0.5 * progress));
    return { tSec: Math.round(spanSec * progress * 10) / 10, x, y: 0, w: cw, h: ch };
  });
  return { srcWidth, srcHeight, dstWidth, dstHeight, method, cropTrack };
}

function mockClipAnalysis(brandName: string, spanSec: number, aspectRatio: AspectRatio, reframe: ReframeMethod, mode: ClipMode) {
  const steps = Math.max(3, Math.min(6, Math.round(spanSec / 2) + 1));
  const trackedBoxes: TrackedBoxSample[] = Array.from({ length: steps }, (_, i) => {
    const progress = steps > 1 ? i / (steps - 1) : 0;
    const tSec = Math.round(spanSec * progress * 10) / 10;
    const xmin = Math.round(280 + 300 * progress);
    const xmax = xmin + 180;
    return {
      tSec,
      detections: [{
        trackId: 1,
        label: brandName,
        isCompetitor: false,
        confidence: Math.round((0.91 + 0.06 * Math.sin(progress * Math.PI)) * 100) / 100,
        box2d: [420, xmin, 600, xmax],
        screenAreaPct: 3.2,
      }],
    };
  });
  const tokens = mode === "SPONSOR"
    ? ["Look", "at", "that", brandName, "stage", "energy", "tonight!"]
    : ["Sunwave", "crowd", "going", "wild", "with", brandName, "right", "now!"];
  const step = Math.min(0.6, spanSec / (tokens.length + 1));
  const transcriptWords: TranscriptWord[] = tokens.map((word, idx) => ({
    word,
    start: Math.round((0.5 + idx * step) * 100) / 100,
    end: Math.round((0.5 + idx * step + step * 0.85) * 100) / 100,
    confidence: 0.96,
  }));
  return {
    trackedBoxes,
    reframeGeometry: mockReframeGeometry(spanSec, aspectRatio, reframe),
    transcriptSnippet: tokens.join(" "),
    transcriptWords,
  };
}
function find<T extends { id: string }>(rows: T[], id: string, what: string): T {
  const row = rows.find(entry => entry.id === id);
  if (!row) throw new ApiError(404, "NOT_FOUND", `This ${what} doesn’t exist.`);
  return row;
}

// The HypeUp team demo account (the api keeps it in team_users).
const TEAM: User = { id: "usr_team_hypeup", role: "ADMIN", displayName: "HypeUp team" };

// Metrics, same definitions as apps/api/hypeup_api/results.py.
function reasons(db: Db, rejected: Submission[]): RejectionReason[] {
  const counts = new Map<string, number>();
  for (const row of rejected) {
    const card = db.scorecards.find(item => item.submissionId === row.id);
    for (const label of new Set(card?.ruleChecks.filter(check => check.result === "FAILED").map(check => check.label) ?? []))
      counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([label, count]) => ({ label, count }));
}

function reach(db: Db, paid: Set<string | undefined>) {
  const cards = db.scorecards.filter(card => paid.has(card.submissionId));
  const known = cards.flatMap(card => card.metrics.views ?? []);
  return { views: known.length ? known.reduce((a, b) => a + b, 0) : undefined, emvEur: cents(cards.reduce((sum, card) => sum + card.emvEur, 0)) };
}

/** Midnight UTC at the start of the period ("7" = today and the 6 days before), or undefined for all time. */
function sinceDay(now: number, days?: number) {
  if (!days) return undefined;
  const start = new Date(now);
  start.setUTCHours(0, 0, 0, 0);
  start.setUTCDate(start.getUTCDate() - (days - 1));
  return start.toISOString().slice(0, 10);
}

function timeline(now: number, videos: Submission[], money: LedgerEntry[], paid: Set<string | undefined>, days?: number): TimelinePoint[] {
  const today = new Date(now).toISOString().slice(0, 10);
  const dates = [...videos.map(row => row.submittedAt.slice(0, 10)), ...money.map(row => row.createdAt.slice(0, 10))].sort();
  const first = days ? sinceDay(now, days)! : dates[0] && dates[0] < today ? dates[0] : sinceDay(now, 7)!;
  const points: TimelinePoint[] = [];
  for (let d = new Date(`${first}T00:00:00Z`); d.toISOString().slice(0, 10) <= today && points.length < 120; d.setUTCDate(d.getUTCDate() + 1)) {
    const date = d.toISOString().slice(0, 10);
    const sent = videos.filter(row => row.submittedAt.slice(0, 10) === date);
    const paidCount = sent.filter(row => paid.has(row.id)).length;
    const rejected = sent.filter(row => row.status === "REJECTED" && !paid.has(row.id)).length;
    points.push({ date, videos: sent.length, paid: paidCount, rejected, waiting: sent.length - paidCount - rejected,
      amountEur: cents(money.filter(row => row.createdAt.slice(0, 10) === date).reduce((sum, row) => sum + row.amountEur, 0)) });
  }
  return points;
}

function summarize(db: Db, campaigns: Campaign[], totals = false, since?: string): EventResults {
  const ids = new Set(campaigns.map(row => row.id));
  const videos = db.submissions.filter(row => ids.has(row.campaignId) && (!since || row.submittedAt >= since));
  const ledger = db.ledger.filter(row => ids.has(row.campaignId) && (!since || row.type === "LOCK" || row.type === "REFUND" || row.createdAt >= since));
  const sum = (type: string) => cents(ledger.filter(row => row.type === type).reduce((total, row) => total + row.amountEur, 0));
  const paid = new Set(ledger.filter(row => row.type === "RELEASE").map(row => row.submissionId));
  const rejected = videos.filter(row => row.status === "REJECTED");
  const spent = cents(sum("RELEASE") + sum("FEE"));
  const price = (row: Submission) => db.offers.find(offer => offer.id === row.offerId)?.offeredPayoutEur
    ?? ruleOf(find(db.campaigns, row.campaignId, "event"), row.ruleId).payoutPerVideoEur;
  const cards = db.scorecards.filter(card => ids.has(card.campaignId));
  const { views, emvEur } = reach(db, paid);
  const single = campaigns.length === 1 && !totals ? campaigns[0] : undefined;
  return {
    ...(single && { campaignId: single.id, title: single.title }),
    videosReceived: videos.length, videosPaid: paid.size, videosRejected: rejected.length,
    videosWaiting: Math.max(0, videos.length - paid.size - rejected.length),
    creators: new Set(videos.map(row => row.influencerId)).size,
    budgetEur: sum("LOCK"), spentEur: spent, heldEur: cents(campaigns.reduce((total, row) => total + row.escrowRemainingEur, 0)),
    returnedEur: sum("REFUND"), ...(paid.size && { costPerPaidVideoEur: cents(spent / paid.size) }),
    blockedEur: cents(rejected.reduce((total, row) => total + price(row), 0)), topRejectionReasons: reasons(db, rejected),
    ...(cards.length && { avgCheckSec: Math.round(cards.reduce((total, card) => total + card.latencyMs, 0) / cards.length / 100) / 10 }),
    ...(views !== undefined && { views, ...(spent && { emvPerEuroSpent: Math.round(100 * emvEur / spent) / 100 }),
      ...(views && { costPer1000ViewsEur: cents(spent * 1000 / views) }) }),
    emvEur, recordings: db.footage.filter(row => ids.has(row.campaignId)).length, clips: db.clips.filter(row => ids.has(row.campaignId)).length,
  };
}

/** Leaderboards, same rules as the api: creators by earnings, brands by spend, events by paid videos. */
function rankings(db: Db, videos: Submission[], money: LedgerEntry[], paid: Set<string | undefined>) {
  const add = (map: Map<string, number>, key: string, n: number) => map.set(key, (map.get(key) ?? 0) + n);
  const earned = new Map<string, number>(), spent = new Map<string, number>(), sent = new Map<string, number>();
  const paidBy = new Map<string, number>(), paidEvent = new Map<string, number>(), received = new Map<string, number>();
  const passed = new Map<string, number>(), rejected = new Map<string, number>();
  for (const row of money) {
    if (row.type === "RELEASE" && row.influencerId) add(earned, row.influencerId, row.amountEur);
    if (row.type === "RELEASE" || row.type === "FEE") add(spent, row.campaignId, row.amountEur);
  }
  for (const row of videos) {
    add(sent, row.influencerId, 1); add(received, row.campaignId, 1);
    if (paid.has(row.id)) { add(paidBy, row.influencerId, 1); add(paidEvent, row.campaignId, 1); }
    if (row.status === "VERIFIED") add(passed, row.influencerId, 1);
    if (row.status === "REJECTED") add(rejected, row.influencerId, 1);
  }
  const get = (map: Map<string, number>, key: string) => map.get(key) ?? 0;
  const brandName = (id: string) => db.users.find(user => user.id === id)?.displayName ?? id;
  const brands = [...new Set(db.campaigns.map(row => row.brandId))].map(brandId => {
    const events = db.campaigns.filter(row => row.brandId === brandId);
    return { brandId, name: brandName(brandId), events: events.length,
      videosPaid: events.reduce((n, row) => n + get(paidEvent, row.id), 0), spentEur: cents(events.reduce((n, row) => n + get(spent, row.id), 0)) };
  }).sort((a, b) => b.spentEur - a.spentEur || b.videosPaid - a.videosPaid).slice(0, 5);
  return {
    topCreators: db.influencers.filter(row => sent.has(row.id))
      .sort((a, b) => get(earned, b.id) - get(earned, a.id) || get(paidBy, b.id) - get(paidBy, a.id) || get(sent, b.id) - get(sent, a.id))
      .slice(0, 5).map(row => {
        const decided = get(passed, row.id) + get(rejected, row.id);
        return { influencerId: row.id, handle: row.handle, platform: row.platform, videosSent: get(sent, row.id), videosPaid: get(paidBy, row.id),
          earnedEur: cents(get(earned, row.id)), ...(decided && { passRatePct: Math.round(1000 * get(passed, row.id) / decided) / 10 }) };
      }),
    topBrands: brands,
    topEvents: [...db.campaigns].sort((a, b) => get(paidEvent, b.id) - get(paidEvent, a.id) || get(received, b.id) - get(received, a.id))
      .slice(0, 5).map(row => ({ campaignId: row.id, title: row.title, brandName: brandName(row.brandId),
        videosReceived: get(received, row.id), videosPaid: get(paidEvent, row.id), spentEur: cents(get(spent, row.id)) })),
  };
}

/** Unit economics, funnel and data coverage, same definitions as the api's platform analytics. */
function business(db: Db, videos: Submission[], money: LedgerEntry[], paid: Set<string | undefined>, since?: string) {
  const pct = (part: number, whole: number) => whole ? Math.round(1000 * part / whole) / 10 : undefined;
  const ids = new Set(videos.map(row => row.id));
  const cards = db.scorecards.filter(card => ids.has(card.submissionId));
  const fees = money.filter(row => row.type === "FEE").reduce((sum, row) => sum + row.amountEur, 0);
  const gmv = fees + money.filter(row => row.type === "RELEASE").reduce((sum, row) => sum + row.amountEur, 0);
  const aiCostUsd = Math.round(cards.reduce((sum, card) => sum + card.auditCostUsd, 0) * 10000) / 10000;
  const first = new Map<string, string>();
  for (const row of videos) if (!first.has(row.campaignId) || row.submittedAt < first.get(row.campaignId)!) first.set(row.campaignId, row.submittedAt);
  const hours = [...first].flatMap(([id, at]) => {
    const event = db.campaigns.find(row => row.id === id);
    return event ? [Math.max(0, (Date.parse(at) - Date.parse(event.createdAt)) / 3_600_000)] : [];
  }).sort((x, y) => x - y);
  const mid = Math.floor(hours.length / 2);
  const median = hours.length ? Math.round((hours.length % 2 ? hours[mid] : (hours[mid - 1] + hours[mid]) / 2) * 10) / 10 : undefined;
  return {
    economics: {
      checks: cards.length, aiCostUsd,
      ...(cards.length && { aiCostPerCheckUsd: Math.round(aiCostUsd / cards.length * 10000) / 10000 }),
      ...(paid.size && { aiCostPerPaidVideoUsd: Math.round(aiCostUsd / paid.size * 10000) / 10000,
        feePerPaidVideoEur: cents(fees / paid.size), checksPerPaidVideo: Math.round(10 * cards.length / paid.size) / 10 }),
    },
    funnel: {
      events: db.campaigns.filter(row => !since || row.createdAt >= since).length, eventsWithVideos: first.size,
      videosReceived: videos.length, videosPassed: videos.filter(row => row.status === "VERIFIED").length, videosPaid: paid.size,
      gmvEur: cents(gmv), ...(gmv && { takeRatePct: pct(fees, gmv) }), ...(median !== undefined && { medianHoursToFirstVideo: median }),
    },
    coverage: {
      creators: db.influencers.length, verifiedCreators: 0, ...(db.influencers.length && { verifiedPct: 0 }),
      videosChecked: cards.length,
      ...(cards.length && { withMeasuredViewsPct: pct(cards.filter(card => card.metrics.views !== null).length, cards.length),
        withTranscriptPct: pct(cards.filter(card => card.transcript.trim()).length, cards.length) }),
      clips: db.clips.length, ...(db.clips.length && { clipsWithTranscriptPct: pct(db.clips.filter(clip => clip.transcriptWords?.length).length, db.clips.length) }),
      ...(db.influencers.length && { creatorsWithTagsPct: pct(db.influencers.filter(row => row.tags.length).length, db.influencers.length) }),
    },
  };
}

/** Per niche, city and platform, hidden under `floor` creators; same definitions as the api. */
function benchmarks(db: Db, videos: Submission[], money: LedgerEntry[], paid: Set<string | undefined>, floor: number): BenchmarkRow[] {
  const gross = new Map<string, number>();
  for (const row of money) if ((row.type === "RELEASE" || row.type === "FEE") && row.submissionId)
    gross.set(row.submissionId, (gross.get(row.submissionId) ?? 0) + row.amountEur);
  const segments = new Map<string, { dimension: BenchmarkRow["dimension"]; segment: string; rows: Submission[] }>();
  for (const row of videos) {
    const who = db.influencers.find(item => item.id === row.influencerId);
    if (!who) continue;
    const keys: [BenchmarkRow["dimension"], string][] = [...who.tags.map(tag => ["TAG", tag] as [BenchmarkRow["dimension"], string]),
      ["PLATFORM", who.platform], ...(who.zone ? [["CITY", who.zone] as [BenchmarkRow["dimension"], string]] : [])];
    for (const [dimension, segment] of keys) {
      const key = `${dimension}:${segment}`;
      if (!segments.has(key)) segments.set(key, { dimension, segment, rows: [] });
      segments.get(key)!.rows.push(row);
    }
  }
  const order = { TAG: 0, CITY: 1, PLATFORM: 2 };
  return [...segments.values()].map(({ dimension, segment, rows }): BenchmarkRow => {
    const creators = new Set(rows.map(row => row.influencerId)).size;
    if (creators < floor) return { dimension, segment, hidden: true };
    const passed = rows.filter(row => row.status === "VERIFIED").length;
    const rejected = rows.filter(row => row.status === "REJECTED");
    const prices = rows.filter(row => paid.has(row.id) && gross.get(row.id)).map(row => gross.get(row.id)!).sort((a, b) => a - b);
    const mid = Math.floor(prices.length / 2);
    const reasons1 = reasons(db, rejected);
    return { dimension, segment, creators, videos: rows.length,
      ...(passed + rejected.length && { passRatePct: Math.round(1000 * passed / (passed + rejected.length)) / 10 }),
      ...(prices.length && { medianCostPerPaidVideoEur: cents(prices.length % 2 ? prices[mid] : (prices[mid - 1] + prices[mid]) / 2) }),
      ...(reasons1.length && { topRejectionReason: reasons1[0].label }) };
  }).sort((a, b) => order[a.dimension] - order[b.dimension] || Number(!!a.hidden) - Number(!!b.hidden) || (b.videos ?? 0) - (a.videos ?? 0));
}
