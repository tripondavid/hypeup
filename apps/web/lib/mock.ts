import {
  RULE_KEYS, type AuditScorecard, type Campaign, type EventClip, type RuleCheckResult, type RuleKey, type RuleResult,
  type Influencer, type Submission, type SuggestedInfluencer, type Tag, type User,
} from "@contracts/types";
import type { Api, NewCampaign, NewOffer, NewSubmission, TikTokConnection, YouTubeConnection } from "./api";
import { ApiError } from "./errors";
import { cents, percent, RULE_NAMES } from "./format";
import { clearMedia, saveMedia, videoLength } from "./media";
import { emv, FRAMES, LOGO_AREA, seed, type Db } from "./mock-seed";
import { approval, earnings } from "./payouts";
import { disclosed, mentions, missingHashtags } from "./rules";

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
    const user = db.users.find(row => row.id === this.token());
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
    const user = this.read().users.find(row => row.id === userId);
    if (!user) throw new ApiError(404, "UNKNOWN_USER", "This account doesn’t exist.");
    return { token: user.id, user };
  }
  me() { return this.query((db, user) => ({ user, influencer: db.influencers.find(row => row.userId === user.id) })); }

  suggestTags(input: { title: string; description: string; targetAudience?: string }) {
    const text = [input.title, input.description, input.targetAudience].join(" ");
    return this.query(() => TAG_WORDS.filter(([, words]) => words.test(text)).map(([tag]) => tag).slice(0, 6));
  }

  async createCampaign(logo: File, data: NewCampaign) {
    if (Date.parse(data.endsAt) <= this.now()) throw new ApiError(400, "BAD_REQUEST", "The end date must be in the future.");
    const logoUrl = await saveMedia(logo);
    return this.change((db, user) => {
      const budgetEur = cents(data.maxVideos * data.payoutPerVideoEur);
      const campaign: Campaign = {
        ...data, id: newId("camp"), brandId: user.id, orgName: user.displayName, logoUrl, status: "OPEN",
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

  topUp(id: string, amountEur: number, addVideos?: number) {
    return this.change(db => {
      const campaign = find(db.campaigns, id, "event");
      this.requireOpen(campaign);
      if (!(amountEur > 0)) throw new ApiError(400, "BAD_REQUEST", "Enter an amount above €0.");
      campaign.budgetEur = cents(campaign.budgetEur + amountEur);
      campaign.escrowRemainingEur = cents(campaign.escrowRemainingEur + amountEur);
      campaign.maxVideos += addVideos ?? Math.floor(Math.round(amountEur * 100) / Math.round(campaign.payoutPerVideoEur * 100));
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
      const freeEur = free(campaign);
      if (offer.offeredPayoutEur > freeEur) {
        throw new ApiError(409, "BUDGET_EXHAUSTED", "The event’s budget is used up.", { freeEur, neededEur: offer.offeredPayoutEur });
      }
      campaign.committedEur = cents(campaign.committedEur + offer.offeredPayoutEur);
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
        const campaign = find(db.campaigns, offer.campaignId, "event");
        campaign.committedEur = cents(campaign.committedEur - offer.offeredPayoutEur);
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
      campaign.committedEur = cents(campaign.committedEur - offer.offeredPayoutEur);
      return offer;
    });
  }

  async submit(video: File, data: NewSubmission) {
    const duration = await videoLength(video);
    const videoUrl = await saveMedia(video);
    return this.change((db, user) => {
      const influencer = this.profile(db, user);
      this.requireOpen(find(db.campaigns, data.campaignId, "event"));
      if (data.offerId && !db.offers.some(row => row.id === data.offerId && row.influencerId === influencer.id
        && row.campaignId === data.campaignId && row.status === "ACCEPTED")) {
        throw new ApiError(409, "OFFER_NOT_ACCEPTED", "Accept the offer before sending a video for it.");
      }
      if (data.offerId && db.submissions.some(row => row.offerId === data.offerId && row.status !== "REJECTED")) throw new ApiError(409, "OFFER_USED", "You already sent a video for this offer.");
      const row: Submission = { ...data, id: newId("sub"), influencerId: influencer.id, videoUrl, submittedAt: this.stamp(), status: "PENDING" };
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
      const needed = find(db.campaigns, row.campaignId, "event").rules.minViews ?? 0;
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

  async uploadFootage(campaignId: string, video: File) {
    const durationSec = await videoLength(video);
    const videoUrl = await saveMedia(video);
    return this.change(db => {
      const row = { id: newId("foot"), campaignId, videoUrl, durationSec, uploadedAt: this.stamp() };
      db.footage.push(row);
      return row;
    });
  }
  makeClips(footageId: string, mode: EventClip["mode"]) {
    return this.change(db => {
      const { campaignId } = find(db.footage, footageId, "footage");
      // Cut from the rehearsal video in advance. The logo is on screen once, so Sponsor mode has one clip.
      const cuts: [file: string, tag: EventClip["reasonTag"], title: string, startSec: number, reason: string][] = mode === "SPONSOR"
        ? [["sponsor-1", "SPONSOR_VISIBLE", "VOLT on the stage screen", 18.5, "The VOLT logo is on screen."]]
        : [
          ["highlight-1", "CROWD_PEAK", "The loudest moment", 18.5, "The sound is at its loudest here."],
          ["highlight-2", "CHORUS_DROP", "The first drop", 6, "The music drops for the first time."],
          ["highlight-3", "ARTIST_MOMENT", "The closing moment", 36, "The show reaches its closing moment."],
        ];
      const clips = cuts.map(([file, reasonTag, title, startSec, reason]): EventClip => ({
        id: newId("clip"), campaignId, footageId, title, mode, reasonTag, startSec, endSec: startSec + 12, reason,
        aspectRatio: "9:16", reframe: mode === "SPONSOR" ? "LOGO_AWARE_CROP" : "FIT_BLUR_PAD", clipUrl: `/demo/${file}.mp4`,
      }));
      db.clips.push(...clips);
      return clips;
    }, 2600);
  }
  clips(campaignId: string) { return this.query(db => db.clips.filter(row => row.campaignId === campaignId)); }
  editClip(id: string, change: { hookText: string }) {
    return this.change(db => Object.assign(find(db.clips, id, "clip"), { hookText: change.hookText || undefined }), 700);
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
    campaign.escrowRemainingEur = cents(campaign.escrowRemainingEur - price);
    if (offer) campaign.committedEur = cents(campaign.committedEur - price);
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
    return changed;
  }

  private audit(db: Db, row: Submission) {
    const campaign = find(db.campaigns, row.campaignId, "event");
    const influencer = find(db.influencers, row.influencerId, "influencer");
    const { rules } = campaign;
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
  onboard(): Promise<{ user: User; influencer?: Influencer }> {
    return Promise.reject(new ApiError(503, "CLERK_NOT_AVAILABLE", "Creating an account needs the live server."));
  }
}

const free = (campaign: Campaign) => cents(campaign.escrowRemainingEur - campaign.committedEur);
const newId = (kind: string) => `${kind}_${crypto.randomUUID().slice(0, 8)}`;
function find<T extends { id: string }>(rows: T[], id: string, what: string): T {
  const row = rows.find(entry => entry.id === id);
  if (!row) throw new ApiError(404, "NOT_FOUND", `This ${what} doesn’t exist.`);
  return row;
}
